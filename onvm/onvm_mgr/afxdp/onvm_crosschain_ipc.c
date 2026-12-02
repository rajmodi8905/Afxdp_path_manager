#include "onvm_crosschain_ipc.h"

#include "onvm_afxdp.h"
#include "onvm_afxdp_chain.h"
#include "onvm_combined_control.h"
#include "onvm_combined_copy.h"
#include "../../../bench/common/bench_packet.h"

#include <errno.h>
#include <limits.h>
#include <sys/eventfd.h>

_Static_assert(sizeof(struct crosschain_desc) == 32,
               "crosschain_desc must remain a 32-byte transport object");
_Static_assert(AFXDP_IPC_DESC_POOL_SIZE >=
               2 * AFXDP_IPC_RING_SIZE + 2 * AFXDP_IPC_BURST,
               "descriptor pool cannot cover both full rings and bursts");

#define CROSSCHAIN_STAT_INC(ipc, field) \
        AFXDP_COUNTER_INC(&(ipc)->stats, field)
#define CROSSCHAIN_STAT_ADD(ipc, field, value) \
        AFXDP_COUNTER_ADD(&(ipc)->stats, field, value)
#define CROSSCHAIN_STAT_LOAD(ipc, field) \
        AFXDP_COUNTER_LOAD(&(ipc)->stats, field)
#define CROSSCHAIN_DESC_FLAG_BENCHMARK (1u << 31)

static unsigned
min_unsigned(unsigned left, unsigned right) {
        return left < right ? left : right;
}

static void
record_handoff_failure(struct crosschain_ipc_ctx *ipc,
                       bool ring_full, bool no_buffer) {
        CROSSCHAIN_STAT_INC(ipc, handoff_failures);
        if (ring_full)
                CROSSCHAIN_STAT_INC(ipc, handoff_ring_full);
        if (no_buffer)
                CROSSCHAIN_STAT_INC(ipc, handoff_no_buffer);
}

static void
record_handoff_copy(struct crosschain_ipc_ctx *ipc, uint32_t bytes,
                    bool benchmark) {
        CROSSCHAIN_STAT_INC(ipc, handoff_copy_packets);
        CROSSCHAIN_STAT_ADD(ipc, handoff_copy_bytes, bytes);
        if (benchmark) {
                CROSSCHAIN_STAT_INC(ipc, benchmark_handoff_copy_packets);
                CROSSCHAIN_STAT_ADD(ipc, benchmark_handoff_copy_bytes, bytes);
        }
}

static void
record_handoff_zero_copy(struct crosschain_ipc_ctx *ipc) {
        CROSSCHAIN_STAT_INC(ipc, handoff_zero_copy_packets);
}

/*
 * Zero copy: present a UMEM frame to ONVM as its own permanent pinned mbuf.
 * Only mbuf metadata is written; the payload stays where the NIC put it.
 */
static struct rte_mbuf *
frame_as_mbuf(struct afxdp_socket_info *xsk, uint64_t data_addr, uint32_t len,
              uint16_t port) {
        struct rte_mbuf *m = afxdp_frame_mbuf(xsk, data_addr);
        uint64_t frame_base;

        if (!m || !afxdp_umem_addr_to_frame(data_addr, &frame_base) ||
            data_addr - frame_base + len > m->buf_len)
                return NULL;
        rte_pktmbuf_reset(m);
        m->data_off = (uint16_t)(data_addr - frame_base);
        m->data_len = (uint16_t)len;
        m->pkt_len = len;
        m->port = port;
        return m;
}

static void
record_completed_handoff(struct crosschain_ipc_ctx *ipc,
                         enum crosschain_direction direction,
                         unsigned packets, uint64_t bytes,
                         unsigned benchmark_packets,
                         uint64_t benchmark_bytes) {
        if (packets == 0)
                return;
        if (direction == CROSSCHAIN_AFXDP_TO_ONVM) {
                CROSSCHAIN_STAT_ADD(ipc, afxdp_to_dpdk_handoffs, packets);
                CROSSCHAIN_STAT_ADD(ipc, benchmark_afxdp_to_dpdk_handoffs,
                                    benchmark_packets);
        } else {
                CROSSCHAIN_STAT_ADD(ipc, dpdk_to_afxdp_handoffs, packets);
                CROSSCHAIN_STAT_ADD(ipc, benchmark_dpdk_to_afxdp_handoffs,
                                    benchmark_packets);
        }
        CROSSCHAIN_STAT_ADD(ipc, handoff_packets, packets);
        CROSSCHAIN_STAT_ADD(ipc, handoff_bytes, bytes);
        CROSSCHAIN_STAT_ADD(ipc, benchmark_handoff_packets,
                            benchmark_packets);
        CROSSCHAIN_STAT_ADD(ipc, benchmark_handoff_bytes, benchmark_bytes);
        CROSSCHAIN_STAT_INC(ipc, handoff_batch_count);
        CROSSCHAIN_STAT_ADD(ipc, handoff_batch_packets, packets);
}

static bool
native_packet_is_benchmark(const struct afxdp_manager_ctx *ctx,
                           const struct afxdp_pkt_holder *pkt) {
        uint8_t *data;
        uint16_t ether_type;
        uint32_t magic;

        if (!ctx || !ctx->xsk_socket || !pkt ||
            pkt->desc.len < 14u + BENCH_HDR_SIZE)
                return false;
        data = xsk_umem__get_data(ctx->xsk_socket->umem->buffer,
                                  pkt->desc.umem_addr);
        memcpy(&ether_type, data + 12, sizeof(ether_type));
        memcpy(&magic, data + 14, sizeof(magic));
        return ntohs(ether_type) == BENCH_ETHERTYPE &&
               ntohl(magic) == BENCH_MAGIC;
}

static bool
mbuf_packet_is_benchmark(const struct rte_mbuf *mbuf) {
        const uint32_t required = 14u + BENCH_HDR_SIZE;
        const uint8_t *data;
        uint16_t ether_type;
        uint32_t magic;

        if (!mbuf || mbuf->pkt_len < required || mbuf->data_len < required)
                return false;
        data = rte_pktmbuf_mtod((struct rte_mbuf *)(uintptr_t)mbuf,
                                const uint8_t *);
        memcpy(&ether_type, data + 12, sizeof(ether_type));
        memcpy(&magic, data + 14, sizeof(magic));
        return ntohs(ether_type) == BENCH_ETHERTYPE &&
               ntohl(magic) == BENCH_MAGIC;
}

const char *
crosschain_mode_name(enum crosschain_mode mode) {
        switch (mode) {
        case CROSSCHAIN_MODE_OFF:
                return "off";
        case CROSSCHAIN_MODE_A2O:
                return "a2o";
        case CROSSCHAIN_MODE_O2A:
                return "o2a";
        case CROSSCHAIN_MODE_BIDIR:
                return "bidir";
        default:
                return "invalid";
        }
}

static int
parse_u16_env(const char *name, uint16_t default_value, uint16_t *value) {
        const char *text = getenv(name);
        char *end = NULL;
        unsigned long parsed;

        if (!text || !*text) {
                *value = default_value;
                return 0;
        }
        errno = 0;
        parsed = strtoul(text, &end, 10);
        if (errno || end == text || *end != '\0' || parsed > UINT16_MAX) {
                AFXDP_LOG_ERR("invalid %s='%s' (expected 0..%u)", name, text,
                              UINT16_MAX);
                return -EINVAL;
        }
        *value = (uint16_t)parsed;
        return 0;
}

static int
load_crosschain_config(struct afxdp_manager_ctx *ctx) {
        struct afxdp_config *cfg = &ctx->cfg;
        const char *mode = getenv("AFXDP_CROSSCHAIN_MODE");
        int ret;

        cfg->crosschain_mode = CROSSCHAIN_MODE_OFF;
        cfg->a2o_after_native = 0;
        cfg->a2o_target_service = 2;
        cfg->o2a_after_service = 1;
        cfg->o2a_target_native = 1;

        if (!mode || !*mode || strcmp(mode, "off") == 0)
                return 0;
        if (strcmp(mode, "a2o") == 0)
                cfg->crosschain_mode = CROSSCHAIN_MODE_A2O;
        else if (strcmp(mode, "o2a") == 0)
                cfg->crosschain_mode = CROSSCHAIN_MODE_O2A;
        else if (strcmp(mode, "bidir") == 0)
                cfg->crosschain_mode = CROSSCHAIN_MODE_BIDIR;
        else {
                AFXDP_LOG_ERR("invalid AFXDP_CROSSCHAIN_MODE='%s'", mode);
                return -EINVAL;
        }

        ret = parse_u16_env("AFXDP_A2O_AFTER_NATIVE", 0,
                            &cfg->a2o_after_native);
        if (ret)
                return ret;
        ret = parse_u16_env("AFXDP_A2O_TARGET_SERVICE", 2,
                            &cfg->a2o_target_service);
        if (ret)
                return ret;
        ret = parse_u16_env("AFXDP_O2A_AFTER_SERVICE", 1,
                            &cfg->o2a_after_service);
        if (ret)
                return ret;
        return parse_u16_env("AFXDP_O2A_TARGET_NATIVE", 1,
                             &cfg->o2a_target_native);
}

static bool
mode_has_a2o(enum crosschain_mode mode) {
        return mode == CROSSCHAIN_MODE_A2O || mode == CROSSCHAIN_MODE_BIDIR;
}

static bool
mode_has_o2a(enum crosschain_mode mode) {
        return mode == CROSSCHAIN_MODE_O2A || mode == CROSSCHAIN_MODE_BIDIR;
}

static void
notify_consumer(const struct afxdp_manager_ctx *ctx, int event_fd) {
        eventfd_t value = 1;

        if (!ctx->cfg.xsk_poll_mode || event_fd < 0)
                return;
        if (eventfd_write(event_fd, value) != 0 && errno != EAGAIN)
                AFXDP_LOG_WARN("cross-chain eventfd write failed: %s",
                               strerror(errno));
}

void
crosschain_drain_eventfd(int event_fd) {
        eventfd_t value;

        if (event_fd < 0)
                return;
        while (eventfd_read(event_fd, &value) == 0) {
        }
        if (errno != EAGAIN)
                AFXDP_LOG_WARN("cross-chain eventfd read failed: %s",
                               strerror(errno));
}

static void
free_ipc_resources(struct crosschain_ipc_ctx *ipc) {
        if (!ipc)
                return;
        if (ipc->a2o_eventfd >= 0)
                close(ipc->a2o_eventfd);
        if (ipc->o2a_eventfd >= 0)
                close(ipc->o2a_eventfd);
        if (ipc->afxdp_to_onvm)
                rte_ring_free(ipc->afxdp_to_onvm);
        if (ipc->onvm_to_afxdp)
                rte_ring_free(ipc->onvm_to_afxdp);
        if (ipc->desc_pool)
                rte_mempool_free(ipc->desc_pool);
        free(ipc);
}

int
crosschain_ipc_init(struct afxdp_manager_ctx *ctx) {
        struct crosschain_ipc_ctx *ipc;
        int ret;

        if (!ctx)
                return -EINVAL;
        ret = load_crosschain_config(ctx);
        if (ret || ctx->cfg.crosschain_mode == CROSSCHAIN_MODE_OFF)
                return ret;
        if (!ctx->cfg.combined_mode || !ctx->chain || !ctx->xsk_socket ||
            !ctx->xsk_socket_dpdk || !ctx->dpdk_mempool ||
            !ctx->onvm_control) {
                AFXDP_LOG_ERR("cross-chain IPC requires a fully initialized combined mode");
                return -EINVAL;
        }

        if (mode_has_a2o(ctx->cfg.crosschain_mode) &&
            (ctx->cfg.a2o_after_native >= ctx->chain->chain_length ||
             ctx->cfg.a2o_target_service == 0 ||
             ctx->cfg.a2o_target_service > ctx->cfg.onvm_chain_length ||
             !combined_onvm_service_ready(ctx,
                                          ctx->cfg.a2o_target_service))) {
                AFXDP_LOG_ERR("invalid/unavailable A2O rule: native=%u service=%u",
                              ctx->cfg.a2o_after_native,
                              ctx->cfg.a2o_target_service);
                return -EINVAL;
        }
        if (mode_has_o2a(ctx->cfg.crosschain_mode) &&
            (ctx->cfg.o2a_after_service == 0 ||
             ctx->cfg.o2a_after_service > ctx->cfg.onvm_chain_length ||
             ctx->cfg.o2a_target_native >= ctx->chain->chain_length ||
             !combined_onvm_service_ready(ctx,
                                          ctx->cfg.o2a_after_service))) {
                AFXDP_LOG_ERR("invalid/unavailable O2A rule: service=%u native=%u",
                              ctx->cfg.o2a_after_service,
                              ctx->cfg.o2a_target_native);
                return -EINVAL;
        }

        ipc = calloc(1, sizeof(*ipc));
        if (!ipc)
                return -ENOMEM;
        ipc->a2o_eventfd = -1;
        ipc->o2a_eventfd = -1;
        ipc->mode = ctx->cfg.crosschain_mode;
        ipc->a2o_rule.enabled = mode_has_a2o(ipc->mode);
        ipc->a2o_rule.source_stage = ctx->cfg.a2o_after_native;
        ipc->a2o_rule.target_stage = ctx->cfg.a2o_target_service;
        ipc->o2a_rule.enabled = mode_has_o2a(ipc->mode);
        ipc->o2a_rule.source_stage = ctx->cfg.o2a_after_service;
        ipc->o2a_rule.target_stage = ctx->cfg.o2a_target_native;

        ipc->afxdp_to_onvm = rte_ring_create(
                "crosschain_a2o", AFXDP_IPC_RING_SIZE, rte_socket_id(),
                RING_F_SP_ENQ | RING_F_SC_DEQ | RING_F_EXACT_SZ);
        ipc->onvm_to_afxdp = rte_ring_create(
                "crosschain_o2a", AFXDP_IPC_RING_SIZE, rte_socket_id(),
                RING_F_SP_ENQ | RING_F_SC_DEQ | RING_F_EXACT_SZ);
        ipc->desc_pool = rte_mempool_create(
                "crosschain_desc_pool", AFXDP_IPC_DESC_POOL_SIZE,
                sizeof(struct crosschain_desc), AFXDP_IPC_BURST, 0,
                NULL, NULL, NULL, NULL, rte_socket_id(), 0);
        ipc->a2o_eventfd = eventfd(0, EFD_NONBLOCK | EFD_CLOEXEC);
        ipc->o2a_eventfd = eventfd(0, EFD_NONBLOCK | EFD_CLOEXEC);
        if (!ipc->afxdp_to_onvm || !ipc->onvm_to_afxdp || !ipc->desc_pool ||
            ipc->a2o_eventfd < 0 || ipc->o2a_eventfd < 0) {
                ret = rte_errno ? -rte_errno : -errno;
                AFXDP_LOG_ERR("failed to initialize cross-chain IPC resources: %s",
                              strerror(-ret));
                free_ipc_resources(ipc);
                return ret;
        }

        ctx->crosschain = ipc;
        AFXDP_LOG_INFO("Cross-chain IPC ready: mode=%s A2O=%u->%u O2A=%u->%u",
                       crosschain_mode_name(ipc->mode),
                       ipc->a2o_rule.source_stage, ipc->a2o_rule.target_stage,
                       ipc->o2a_rule.source_stage, ipc->o2a_rule.target_stage);
        return 0;
}

bool
crosschain_should_a2o(const struct afxdp_manager_ctx *ctx,
                      uint16_t native_position,
                      const struct afxdp_pkt_holder *pkt) {
        const struct crosschain_ipc_ctx *ipc = ctx ? ctx->crosschain : NULL;

        return ipc && pkt && ipc->a2o_rule.enabled &&
               native_position == ipc->a2o_rule.source_stage &&
               pkt->meta.action != AFXDP_NF_ACTION_DROP &&
               !(pkt->meta.flags & AFXDP_PKT_FLAG_CROSSCHAIN_DONE);
}

bool
crosschain_should_o2a(const struct afxdp_manager_ctx *ctx,
                      uint16_t service_id,
                      const struct rte_mbuf *pkt) {
        const struct crosschain_ipc_ctx *ipc = ctx ? ctx->crosschain : NULL;
        const struct onvm_pkt_meta *meta;

        if (!ipc || !pkt || !ipc->o2a_rule.enabled ||
            service_id != ipc->o2a_rule.source_stage)
                return false;
        meta = onvm_get_pkt_meta((struct rte_mbuf *)(uintptr_t)pkt);
        return meta->action != ONVM_NF_ACTION_DROP &&
               !(meta->flags & ONVM_PKT_FLAG_CROSSCHAIN_DONE);
}

unsigned
crosschain_a2o_export_capacity(const struct afxdp_manager_ctx *ctx) {
        const struct crosschain_ipc_ctx *ipc = ctx ? ctx->crosschain : NULL;
        unsigned capacity;

        if (!ipc || !ipc->a2o_rule.enabled)
                return 0;
        capacity = rte_ring_free_count(ipc->afxdp_to_onvm);
        capacity = min_unsigned(capacity,
                                rte_mempool_avail_count(ipc->desc_pool));
        return min_unsigned(capacity, AFXDP_IPC_BURST);
}

unsigned
crosschain_o2a_export_capacity(const struct afxdp_manager_ctx *ctx) {
        const struct crosschain_ipc_ctx *ipc = ctx ? ctx->crosschain : NULL;
        unsigned capacity;

        if (!ipc || !ipc->o2a_rule.enabled || !ctx->xsk_socket)
                return 0;
        /* Zero copy borrows no Slice-A frame: the packet keeps its own. */
        capacity = rte_ring_free_count(ipc->onvm_to_afxdp);
        capacity = min_unsigned(capacity,
                                rte_mempool_avail_count(ipc->desc_pool));
        return min_unsigned(capacity, AFXDP_IPC_BURST);
}

unsigned
crosschain_export_a2o(struct afxdp_manager_ctx *ctx,
                      uint16_t source_position,
                      struct afxdp_pkt_holder **pkts,
                      unsigned count) {
        struct crosschain_ipc_ctx *ipc = ctx ? ctx->crosschain : NULL;
        unsigned transferred = 0;

        if (!ctx || !ctx->chain || !ctx->xsk_socket || !pkts)
                return 0;
        for (unsigned i = 0; i < count; i++) {
                struct afxdp_pkt_holder *pkt = pkts[i];
                struct crosschain_desc *desc = NULL;
                bool valid = ipc && ipc->a2o_rule.enabled && pkt &&
                        pkt->desc.len > 0 &&
                        pkt->desc.len <= COMBINED_MAX_PACKET_SIZE &&
                        pkt->desc.len <= AFXDP_FRAME_SIZE &&
                        afxdp_addr_belongs_to_socket(ctx->xsk_socket,
                                                     pkt->desc.umem_addr);

                if (!valid) {
                        if (ipc) {
                                CROSSCHAIN_STAT_INC(ipc, a2o_import_drops);
                                record_handoff_failure(ipc, false, false);
                        }
                        if (pkt)
                                afxdp_free_umem_frame(ctx->xsk_socket,
                                                      pkt->desc.umem_addr);
                        continue;
                }
                if (rte_mempool_get(ipc->desc_pool,
                                    (void **)&desc) != 0) {
                        CROSSCHAIN_STAT_INC(ipc, a2o_desc_exhausted);
                        record_handoff_failure(ipc, false, true);
                        afxdp_free_umem_frame(ctx->xsk_socket,
                                              pkt->desc.umem_addr);
                        continue;
                }
                *desc = (struct crosschain_desc) {
                        .data_addr = pkt->desc.umem_addr,
                        .len = pkt->desc.len,
                        .source_stage = source_position,
                        .target_stage = ipc->a2o_rule.target_stage,
                        .direction = CROSSCHAIN_AFXDP_TO_ONVM,
                        .origin_port = 0,
                        .hop_count = 1,
                        .owner_slice = CROSSCHAIN_OWNER_SLICE_A,
                        .flags = pkt->meta.flags |
                                (native_packet_is_benchmark(ctx, pkt)
                                 ? CROSSCHAIN_DESC_FLAG_BENCHMARK : 0),
                };
                if (!afxdp_frame_transition(ctx->xsk_socket,
                                            desc->data_addr,
                                            AFXDP_FRAME_NATIVE_NF,
                                            AFXDP_FRAME_IPC_A2O)) {
                        rte_mempool_put(ipc->desc_pool, desc);
                        afxdp_free_umem_frame(ctx->xsk_socket,
                                              pkt->desc.umem_addr);
                        CROSSCHAIN_STAT_INC(ipc, a2o_import_drops);
                        record_handoff_failure(ipc, false, false);
                        continue;
                }
                /* INVARIANT: a successful enqueue transfers exclusive
                 * descriptor + Slice-A frame ownership to the IPC ring. */
                if (rte_ring_enqueue(ipc->afxdp_to_onvm, desc) != 0) {
                        CROSSCHAIN_STAT_INC(ipc, a2o_ring_full);
                        record_handoff_failure(ipc, true, false);
                        rte_mempool_put(ipc->desc_pool, desc);
                        afxdp_free_umem_frame(ctx->xsk_socket,
                                              pkt->desc.umem_addr);
                        continue;
                }
                transferred++;
                CROSSCHAIN_STAT_INC(ipc, a2o_enqueued);
                CROSSCHAIN_STAT_ADD(ipc, a2o_bytes, pkt->desc.len);
        }
        (void)afxdp_holder_free_burst(ctx->chain, pkts, count);
        if (transferred > 0) {
                afxdp_counter_update_max(&ipc->stats.a2o_ring_high_water,
                        rte_ring_count(ipc->afxdp_to_onvm));
                notify_consumer(ctx, ipc->a2o_eventfd);
        }
        return transferred;
}

/* The descriptor's owner slice must be the frame's real home slice. */
static bool
desc_owner_matches(struct afxdp_manager_ctx *ctx,
                   const struct crosschain_desc *desc) {
        struct afxdp_socket_info *home =
                afxdp_frame_home_socket(ctx->xsk_socket, desc->data_addr);

        if (!home)
                return false;
        return desc->owner_slice == (home == ctx->xsk_socket
                                     ? CROSSCHAIN_OWNER_SLICE_A
                                     : CROSSCHAIN_OWNER_SLICE_B);
}

static bool
valid_ipc_desc(struct afxdp_manager_ctx *ctx,
               const struct crosschain_desc *desc,
               enum crosschain_direction direction,
               uint16_t target_stage) {
        struct crosschain_ipc_ctx *ipc = ctx->crosschain;

        if (!desc || desc->direction != direction || desc->hop_count != 1 ||
            desc->target_stage != target_stage || desc->len == 0 ||
            desc->len > COMBINED_MAX_PACKET_SIZE ||
            desc->len > AFXDP_FRAME_SIZE) {
                CROSSCHAIN_STAT_INC(ipc, malformed_desc);
                if (desc && desc->hop_count != 1)
                        CROSSCHAIN_STAT_INC(ipc, hop_guard_rejects);
                return false;
        }
        if (!desc_owner_matches(ctx, desc) ||
            (direction == CROSSCHAIN_AFXDP_TO_ONVM &&
             desc->owner_slice != CROSSCHAIN_OWNER_SLICE_A)) {
                CROSSCHAIN_STAT_INC(ipc, wrong_owner_slice);
                return false;
        }
        return true;
}

static void
reclaim_desc_frame(struct afxdp_manager_ctx *ctx,
                   const struct crosschain_desc *desc,
                   enum afxdp_frame_state expected) {
        if (!desc || !desc_owner_matches(ctx, desc))
                return;
        /* A malformed descriptor may name a valid Slice-A address owned by a
         * different subsystem. Reclaim only after acquiring the expected IPC
         * state, never merely because the address is in range. */
        if (afxdp_frame_transition(ctx->xsk_socket, desc->data_addr, expected,
                                   AFXDP_FRAME_ALLOCATED))
                afxdp_free_umem_frame(ctx->xsk_socket, desc->data_addr);
}

unsigned
crosschain_import_a2o(struct afxdp_manager_ctx *ctx, unsigned budget) {
        struct crosschain_ipc_ctx *ipc = ctx ? ctx->crosschain : NULL;
        struct crosschain_desc *descs[AFXDP_IPC_BURST];
        struct rte_mbuf *mbufs[AFXDP_IPC_BURST];
        uint32_t lengths[AFXDP_IPC_BURST];
        bool benchmarks[AFXDP_IPC_BURST];
        unsigned converted = 0;
        unsigned dequeued;

        if (!ipc || !ipc->a2o_rule.enabled || budget == 0 ||
            !combined_onvm_service_ready(ctx, ipc->a2o_rule.target_stage))
                return 0;
        budget = min_unsigned(budget, AFXDP_IPC_BURST);
        budget = min_unsigned(budget, rte_ring_count(ipc->afxdp_to_onvm));
        budget = min_unsigned(budget, combined_onvm_service_capacity(
                ctx, ipc->a2o_rule.target_stage));
        if (budget == 0)
                return 0;
        dequeued = rte_ring_dequeue_burst(ipc->afxdp_to_onvm,
                                          (void **)descs, budget, NULL);
        CROSSCHAIN_STAT_ADD(ipc, a2o_dequeued, dequeued);
        for (unsigned i = 0; i < dequeued; i++) {
                struct crosschain_desc *desc = descs[i];
                struct rte_mbuf *mbuf = NULL;

                if (!valid_ipc_desc(ctx, desc, CROSSCHAIN_AFXDP_TO_ONVM,
                                    ipc->a2o_rule.target_stage)) {
                        reclaim_desc_frame(ctx, desc,
                                           AFXDP_FRAME_IPC_A2O);
                        rte_mempool_put(ipc->desc_pool, desc);
                        CROSSCHAIN_STAT_INC(ipc, a2o_import_drops);
                        record_handoff_failure(ipc, false, false);
                        continue;
                }
                if (!afxdp_frame_transition(ctx->xsk_socket,
                                            desc->data_addr,
                                            AFXDP_FRAME_IPC_A2O,
                                            AFXDP_FRAME_DPDK_OWNED)) {
                        /* A failed transition means this descriptor does not
                         * currently own the named frame; do not free it. */
                        rte_mempool_put(ipc->desc_pool, desc);
                        CROSSCHAIN_STAT_INC(ipc, a2o_import_drops);
                        record_handoff_failure(ipc, false, false);
                        continue;
                }
                /* Zero copy: the Slice-A frame's own pinned mbuf carries the
                 * packet into ONVM. No mbuf allocation, no payload copy, and
                 * the frame stays in use; it returns to Pool A when an NF
                 * frees the mbuf or after Port 1 TX completion. */
                mbuf = frame_as_mbuf(ctx->xsk_socket, desc->data_addr,
                                     desc->len, desc->origin_port);
                if (!mbuf) {
                        CROSSCHAIN_STAT_INC(ipc, a2o_mbuf_exhausted);
                        record_handoff_failure(ipc, false, true);
                        afxdp_free_umem_frame(ctx->xsk_socket,
                                              desc->data_addr);
                        rte_mempool_put(ipc->desc_pool, desc);
                        CROSSCHAIN_STAT_INC(ipc, a2o_import_drops);
                        continue;
                }
                record_handoff_zero_copy(ipc);
                {
                        struct onvm_pkt_meta *meta = onvm_get_pkt_meta(mbuf);
                        memset(meta, 0, sizeof(*meta));
                        meta->action = ONVM_NF_ACTION_NEXT;
                        meta->chain_index = (uint8_t)(desc->target_stage - 1);
                        meta->flags = ONVM_PKT_FLAG_CROSSCHAIN_DONE;
                }
                lengths[converted] = desc->len;
                benchmarks[converted] =
                        (desc->flags & CROSSCHAIN_DESC_FLAG_BENCHMARK) != 0;
                rte_mempool_put(ipc->desc_pool, desc);
                mbufs[converted++] = mbuf;
        }
        if (converted == 0)
                return 0;
        {
                uint64_t sent_bytes = 0;
                uint64_t benchmark_bytes = 0;
                unsigned benchmark_packets = 0;
                unsigned sent = combined_onvm_enqueue_service(
                        ctx, ipc->a2o_rule.target_stage, mbufs, converted);
                for (unsigned i = 0; i < sent; i++) {
                        sent_bytes += lengths[i];
                        if (benchmarks[i]) {
                                benchmark_packets++;
                                benchmark_bytes += lengths[i];
                        }
                }
                CROSSCHAIN_STAT_ADD(ipc, a2o_import_drops, converted - sent);
                CROSSCHAIN_STAT_ADD(ipc, handoff_failures, converted - sent);
                record_completed_handoff(ipc, CROSSCHAIN_AFXDP_TO_ONVM,
                                         sent, sent_bytes,
                                         benchmark_packets, benchmark_bytes);
                return sent;
        }
}

/*
 * Zero-copy O2A: the packet's own UMEM frame (either slice) becomes the IPC
 * descriptor's frame; the mbuf header simply stops being used. Consumes the
 * mbuf: on any failure it is freed, which returns the frame to its pool.
 */
static bool
export_o2a_zero_copy(struct afxdp_manager_ctx *ctx,
                     struct crosschain_ipc_ctx *ipc, uint16_t source_service,
                     struct rte_mbuf *mbuf, uint64_t data_addr) {
        struct crosschain_desc *desc = NULL;
        struct afxdp_socket_info *home;
        bool benchmark;

        if (rte_ring_free_count(ipc->onvm_to_afxdp) == 0) {
                CROSSCHAIN_STAT_INC(ipc, o2a_ring_full);
                record_handoff_failure(ipc, true, false);
                goto drop;
        }
        if (rte_mempool_get(ipc->desc_pool, (void **)&desc) != 0) {
                CROSSCHAIN_STAT_INC(ipc, o2a_desc_exhausted);
                record_handoff_failure(ipc, false, true);
                goto drop;
        }
        home = afxdp_frame_home_socket(ctx->xsk_socket, data_addr);
        benchmark = mbuf_packet_is_benchmark(mbuf);
        *desc = (struct crosschain_desc) {
                .data_addr = data_addr,
                .len = mbuf->data_len,
                .source_stage = source_service,
                .target_stage = ipc->o2a_rule.target_stage,
                .direction = CROSSCHAIN_ONVM_TO_AFXDP,
                .origin_port = (uint8_t)mbuf->port,
                .hop_count = 1,
                .owner_slice = home == ctx->xsk_socket
                        ? CROSSCHAIN_OWNER_SLICE_A : CROSSCHAIN_OWNER_SLICE_B,
                .flags = onvm_get_pkt_meta(mbuf)->flags |
                        (benchmark ? CROSSCHAIN_DESC_FLAG_BENCHMARK : 0),
        };
        if (!afxdp_frame_transition(ctx->xsk_socket, data_addr,
                                    AFXDP_FRAME_DPDK_OWNED,
                                    AFXDP_FRAME_IPC_O2A)) {
                rte_mempool_put(ipc->desc_pool, desc);
                CROSSCHAIN_STAT_INC(ipc, o2a_import_drops);
                record_handoff_failure(ipc, false, false);
                goto drop;
        }
        /* Ethernet reflection is deferred to final physical Port 0 egress. */
        if (rte_ring_enqueue(ipc->onvm_to_afxdp, desc) != 0) {
                (void)afxdp_frame_transition(ctx->xsk_socket, data_addr,
                                             AFXDP_FRAME_IPC_O2A,
                                             AFXDP_FRAME_DPDK_OWNED);
                rte_mempool_put(ipc->desc_pool, desc);
                CROSSCHAIN_STAT_INC(ipc, o2a_ring_full);
                record_handoff_failure(ipc, true, false);
                goto drop;
        }
        CROSSCHAIN_STAT_INC(ipc, o2a_enqueued);
        CROSSCHAIN_STAT_ADD(ipc, o2a_bytes, mbuf->data_len);
        record_handoff_zero_copy(ipc);
        return true;
drop:
        rte_pktmbuf_free(mbuf); /* returns the frame to its home pool */
        return false;
}

unsigned
crosschain_export_o2a(struct afxdp_manager_ctx *ctx,
                      uint16_t source_service,
                      struct rte_mbuf **pkts,
                      unsigned count) {
        struct crosschain_ipc_ctx *ipc = ctx ? ctx->crosschain : NULL;
        unsigned transferred = 0;

        if (!ctx || !ctx->xsk_socket || !pkts)
                return 0;
        for (unsigned i = 0; i < count; i++) {
                struct rte_mbuf *mbuf = pkts[i];
                struct crosschain_desc *desc = NULL;
                uint64_t frame = AFXDP_INVALID_UMEM_FRAME;
                uint64_t zc_addr = 0;
                int payload_len;

                if (!ipc || !ipc->o2a_rule.enabled || !mbuf)
                        goto consume;
                if (afxdp_zc_mbuf_to_frame(ctx->xsk_socket, mbuf,
                                           &zc_addr) == 0) {
                        /* Zero copy: the mbuf's own frame continues as a
                         * native holder; consumed on success and failure. */
                        if (export_o2a_zero_copy(ctx, ipc, source_service,
                                                 mbuf, zc_addr))
                                transferred++;
                        continue;
                }
                /* Not a UMEM frame's own mbuf (e.g. Port-1 RX before phase
                 * 4): legacy copy into a Slice-A frame, counted. */
                CROSSCHAIN_STAT_INC(ipc, unsupported_mbuf);
                payload_len = combined_mbuf_payload_length(mbuf);
                if (payload_len < 0 || payload_len > AFXDP_FRAME_SIZE) {
                        CROSSCHAIN_STAT_INC(ipc, o2a_import_drops);
                        record_handoff_failure(ipc, false, false);
                        goto consume;
                }
                if (rte_ring_free_count(ipc->onvm_to_afxdp) == 0) {
                        CROSSCHAIN_STAT_INC(ipc, o2a_ring_full);
                        record_handoff_failure(ipc, true, false);
                        goto consume;
                }
                if (rte_mempool_get(ipc->desc_pool,
                                    (void **)&desc) != 0) {
                        CROSSCHAIN_STAT_INC(ipc, o2a_desc_exhausted);
                        record_handoff_failure(ipc, false, true);
                        goto consume;
                }
                if (afxdp_frames_available(ctx->xsk_socket) <=
                    AFXDP_IPC_SLICE_A_FREE_RESERVE) {
                        CROSSCHAIN_STAT_INC(ipc,
                                            o2a_frame_reserve_blocked);
                        record_handoff_failure(ipc, false, true);
                        rte_mempool_put(ipc->desc_pool, desc);
                        goto consume;
                }
                frame = afxdp_alloc_umem_frame(ctx->xsk_socket);
                if (frame == AFXDP_INVALID_UMEM_FRAME) {
                        CROSSCHAIN_STAT_INC(ipc, o2a_frame_exhausted);
                        record_handoff_failure(ipc, false, true);
                        rte_mempool_put(ipc->desc_pool, desc);
                        goto consume;
                }
                if (combined_copy_mbuf_to_frame(
                            mbuf, xsk_umem__get_data(ctx->umem->buffer, frame),
                            AFXDP_FRAME_SIZE) < 0) {
                        afxdp_free_umem_frame(ctx->xsk_socket, frame);
                        rte_mempool_put(ipc->desc_pool, desc);
                        CROSSCHAIN_STAT_INC(ipc, o2a_import_drops);
                        record_handoff_failure(ipc, false, false);
                        goto consume;
                }
                {
                        bool benchmark = mbuf_packet_is_benchmark(mbuf);
                        record_handoff_copy(ipc, (uint32_t)payload_len,
                                            benchmark);
                        *desc = (struct crosschain_desc) {
                                .data_addr = frame,
                                .len = (uint32_t)payload_len,
                                .source_stage = source_service,
                                .target_stage = ipc->o2a_rule.target_stage,
                                .direction = CROSSCHAIN_ONVM_TO_AFXDP,
                                .origin_port = (uint8_t)mbuf->port,
                                .hop_count = 1,
                                .owner_slice = CROSSCHAIN_OWNER_SLICE_A,
                                .flags = onvm_get_pkt_meta(mbuf)->flags |
                                        (benchmark
                                         ? CROSSCHAIN_DESC_FLAG_BENCHMARK : 0),
                        };
                }
                if (!afxdp_frame_transition(ctx->xsk_socket, frame,
                                            AFXDP_FRAME_ALLOCATED,
                                            AFXDP_FRAME_IPC_O2A)) {
                        afxdp_free_umem_frame(ctx->xsk_socket, frame);
                        rte_mempool_put(ipc->desc_pool, desc);
                        CROSSCHAIN_STAT_INC(ipc, o2a_import_drops);
                        record_handoff_failure(ipc, false, false);
                        goto consume;
                }
                /* Ethernet reflection is intentionally deferred until final
                 * physical Port0 egress. IPC only replaces representations. */
                if (rte_ring_enqueue(ipc->onvm_to_afxdp, desc) != 0) {
                        CROSSCHAIN_STAT_INC(ipc, o2a_ring_full);
                        record_handoff_failure(ipc, true, false);
                        afxdp_free_umem_frame(ctx->xsk_socket, frame);
                        rte_mempool_put(ipc->desc_pool, desc);
                        goto consume;
                }
                transferred++;
                CROSSCHAIN_STAT_INC(ipc, o2a_enqueued);
                CROSSCHAIN_STAT_ADD(ipc, o2a_bytes, payload_len);
consume:
                if (mbuf)
                        rte_pktmbuf_free(mbuf);
        }
        if (ipc && transferred > 0) {
                afxdp_counter_update_max(&ipc->stats.o2a_ring_high_water,
                        rte_ring_count(ipc->onvm_to_afxdp));
                notify_consumer(ctx, ipc->o2a_eventfd);
        }
        return transferred;
}

unsigned
crosschain_import_o2a(struct afxdp_manager_ctx *ctx, unsigned budget) {
        struct crosschain_ipc_ctx *ipc = ctx ? ctx->crosschain : NULL;
        struct crosschain_desc *descs[AFXDP_IPC_BURST];
        struct afxdp_pkt_holder *holders[AFXDP_IPC_BURST];
        struct afxdp_pkt_holder *valid[AFXDP_IPC_BURST];
        uint32_t lengths[AFXDP_IPC_BURST];
        bool benchmarks[AFXDP_IPC_BURST];
        unsigned holder_count;
        unsigned valid_count = 0;
        unsigned dequeued;
        uint16_t target;

        if (!ipc || !ipc->o2a_rule.enabled || !ctx->chain || budget == 0)
                return 0;
        target = ipc->o2a_rule.target_stage;
        budget = min_unsigned(budget, AFXDP_IPC_BURST);
        budget = min_unsigned(budget, rte_ring_count(ipc->onvm_to_afxdp));
        if (ctx->chain->chain_length > 1) {
                struct afxdp_nf *nf = &ctx->chain->nfs[
                        ctx->chain->chain_order[target]];
                budget = min_unsigned(budget, rte_ring_free_count(
                        (struct rte_ring *)nf->rx_ring));
        }
        holder_count = afxdp_holder_alloc_burst(ctx->chain, holders, budget);
        if (holder_count == 0)
                return 0;
        dequeued = rte_ring_dequeue_burst(ipc->onvm_to_afxdp,
                                          (void **)descs, holder_count, NULL);
        if (dequeued < holder_count)
                (void)afxdp_holder_free_burst(ctx->chain, &holders[dequeued],
                                              holder_count - dequeued);
        CROSSCHAIN_STAT_ADD(ipc, o2a_dequeued, dequeued);
        for (unsigned i = 0; i < dequeued; i++) {
                struct crosschain_desc *desc = descs[i];
                struct afxdp_pkt_holder *holder = holders[i];

                if (!valid_ipc_desc(ctx, desc, CROSSCHAIN_ONVM_TO_AFXDP,
                                    target)) {
                        reclaim_desc_frame(ctx, desc,
                                           AFXDP_FRAME_IPC_O2A);
                        rte_mempool_put(ipc->desc_pool, desc);
                        (void)afxdp_holder_free_burst(ctx->chain, &holder, 1);
                        CROSSCHAIN_STAT_INC(ipc, o2a_import_drops);
                        record_handoff_failure(ipc, false, false);
                        continue;
                }
                holder->desc.umem_addr = desc->data_addr;
                holder->desc.len = desc->len;
                holder->meta.action = AFXDP_NF_ACTION_NEXT;
                holder->meta.chain_index = (uint8_t)target;
                holder->meta.destination = 0;
                holder->meta.flags = AFXDP_PKT_FLAG_CROSSCHAIN_DONE;
                if (!afxdp_frame_transition(ctx->xsk_socket, desc->data_addr,
                                            AFXDP_FRAME_IPC_O2A,
                                            AFXDP_FRAME_NATIVE_NF)) {
                        /* A failed transition means another state owns the
                         * frame; returning it here could cause a double use. */
                        rte_mempool_put(ipc->desc_pool, desc);
                        (void)afxdp_holder_free_burst(ctx->chain, &holder, 1);
                        CROSSCHAIN_STAT_INC(ipc, o2a_import_drops);
                        record_handoff_failure(ipc, false, false);
                        continue;
                }
                /* The holder becomes the sole frame owner before the
                 * descriptor returns to the pool. */
                lengths[valid_count] = holder->desc.len;
                benchmarks[valid_count] =
                        (desc->flags & CROSSCHAIN_DESC_FLAG_BENCHMARK) != 0;
                rte_mempool_put(ipc->desc_pool, desc);
                valid[valid_count++] = holder;
        }
        if (valid_count == 0)
                return 0;
        {
                uint64_t injected_bytes = 0;
                uint64_t benchmark_bytes = 0;
                unsigned benchmark_packets = 0;
                unsigned injected = afxdp_native_inject_holders(
                        ctx, valid, valid_count, target);
                for (unsigned i = 0; i < injected; i++) {
                        injected_bytes += lengths[i];
                        if (benchmarks[i]) {
                                benchmark_packets++;
                                benchmark_bytes += lengths[i];
                        }
                }
                CROSSCHAIN_STAT_ADD(ipc, o2a_import_drops,
                                    valid_count - injected);
                CROSSCHAIN_STAT_ADD(ipc, handoff_failures,
                                    valid_count - injected);
                record_completed_handoff(ipc, CROSSCHAIN_ONVM_TO_AFXDP,
                                         injected, injected_bytes,
                                         benchmark_packets, benchmark_bytes);
                return injected;
        }
}

void
crosschain_print_stats(const struct afxdp_manager_ctx *ctx, bool json) {
        const struct crosschain_ipc_ctx *ipc = ctx ? ctx->crosschain : NULL;

        if (!ipc)
                return;
        if (json) {
                printf("{\"crosschain_ready\":true,\"mode\":\"%s\","
                       "\"handoff_mechanism\":\"single-copy\","
                       "\"afxdp_to_dpdk_mechanism\":"
                       "\"single-copy-umem-to-mbuf\","
                       "\"dpdk_to_afxdp_mechanism\":"
                       "\"single-copy-mbuf-to-umem\","
                       "\"handoff_descriptor_conversion\":true,"
                       "\"dpdk_to_afxdp_handoffs\":%lu,"
                       "\"afxdp_to_dpdk_handoffs\":%lu,"
                       "\"handoff_packets\":%lu,"
                       "\"handoff_bytes\":%lu,"
                       "\"handoff_zero_copy_packets\":%lu,"
                       "\"handoff_copy_packets\":%lu,"
                       "\"handoff_copy_bytes\":%lu,"
                       "\"handoff_failures\":%lu,"
                       "\"handoff_ring_full\":%lu,"
                       "\"handoff_no_buffer\":%lu,"
                       "\"handoff_batch_count\":%lu,"
                       "\"handoff_batch_packets\":%lu,"
                       "\"benchmark_dpdk_to_afxdp_handoffs\":%lu,"
                       "\"benchmark_afxdp_to_dpdk_handoffs\":%lu,"
                       "\"benchmark_handoff_packets\":%lu,"
                       "\"benchmark_handoff_bytes\":%lu,"
                       "\"benchmark_handoff_copy_packets\":%lu,"
                       "\"benchmark_handoff_copy_bytes\":%lu,"
                       "\"a2o_depth\":%u,\"o2a_depth\":%u,"
                       "\"a2o_enqueued\":%lu,\"a2o_dequeued\":%lu,"
                       "\"a2o_bytes\":%lu,\"a2o_ring_full\":%lu,"
                       "\"a2o_desc_exhausted\":%lu,"
                       "\"a2o_mbuf_exhausted\":%lu,"
                       "\"a2o_import_drops\":%lu,"
                       "\"a2o_ring_high_water\":%lu,"
                       "\"o2a_enqueued\":%lu,\"o2a_dequeued\":%lu,"
                       "\"o2a_bytes\":%lu,\"o2a_ring_full\":%lu,"
                       "\"o2a_desc_exhausted\":%lu,"
                       "\"o2a_frame_exhausted\":%lu,"
                       "\"o2a_frame_reserve_blocked\":%lu,"
                       "\"o2a_import_drops\":%lu,"
                       "\"o2a_ring_high_water\":%lu,"
                       "\"malformed_desc\":%lu,\"wrong_owner_slice\":%lu,"
                       "\"hop_guard_rejects\":%lu,"
                       "\"shutdown_desc_drained\":%lu,"
                       "\"unsupported_mbuf\":%lu}\n",
                       crosschain_mode_name(ipc->mode),
                       CROSSCHAIN_STAT_LOAD(ipc, dpdk_to_afxdp_handoffs),
                       CROSSCHAIN_STAT_LOAD(ipc, afxdp_to_dpdk_handoffs),
                       CROSSCHAIN_STAT_LOAD(ipc, handoff_packets),
                       CROSSCHAIN_STAT_LOAD(ipc, handoff_bytes),
                       CROSSCHAIN_STAT_LOAD(ipc, handoff_zero_copy_packets),
                       CROSSCHAIN_STAT_LOAD(ipc, handoff_copy_packets),
                       CROSSCHAIN_STAT_LOAD(ipc, handoff_copy_bytes),
                       CROSSCHAIN_STAT_LOAD(ipc, handoff_failures),
                       CROSSCHAIN_STAT_LOAD(ipc, handoff_ring_full),
                       CROSSCHAIN_STAT_LOAD(ipc, handoff_no_buffer),
                       CROSSCHAIN_STAT_LOAD(ipc, handoff_batch_count),
                       CROSSCHAIN_STAT_LOAD(ipc, handoff_batch_packets),
                       CROSSCHAIN_STAT_LOAD(
                               ipc, benchmark_dpdk_to_afxdp_handoffs),
                       CROSSCHAIN_STAT_LOAD(
                               ipc, benchmark_afxdp_to_dpdk_handoffs),
                       CROSSCHAIN_STAT_LOAD(ipc, benchmark_handoff_packets),
                       CROSSCHAIN_STAT_LOAD(ipc, benchmark_handoff_bytes),
                       CROSSCHAIN_STAT_LOAD(
                               ipc, benchmark_handoff_copy_packets),
                       CROSSCHAIN_STAT_LOAD(ipc,
                                            benchmark_handoff_copy_bytes),
                       rte_ring_count(ipc->afxdp_to_onvm),
                       rte_ring_count(ipc->onvm_to_afxdp),
                       CROSSCHAIN_STAT_LOAD(ipc, a2o_enqueued),
                       CROSSCHAIN_STAT_LOAD(ipc, a2o_dequeued),
                       CROSSCHAIN_STAT_LOAD(ipc, a2o_bytes),
                       CROSSCHAIN_STAT_LOAD(ipc, a2o_ring_full),
                       CROSSCHAIN_STAT_LOAD(ipc, a2o_desc_exhausted),
                       CROSSCHAIN_STAT_LOAD(ipc, a2o_mbuf_exhausted),
                       CROSSCHAIN_STAT_LOAD(ipc, a2o_import_drops),
                       CROSSCHAIN_STAT_LOAD(ipc, a2o_ring_high_water),
                       CROSSCHAIN_STAT_LOAD(ipc, o2a_enqueued),
                       CROSSCHAIN_STAT_LOAD(ipc, o2a_dequeued),
                       CROSSCHAIN_STAT_LOAD(ipc, o2a_bytes),
                       CROSSCHAIN_STAT_LOAD(ipc, o2a_ring_full),
                       CROSSCHAIN_STAT_LOAD(ipc, o2a_desc_exhausted),
                       CROSSCHAIN_STAT_LOAD(ipc, o2a_frame_exhausted),
                       CROSSCHAIN_STAT_LOAD(ipc, o2a_frame_reserve_blocked),
                       CROSSCHAIN_STAT_LOAD(ipc, o2a_import_drops),
                       CROSSCHAIN_STAT_LOAD(ipc, o2a_ring_high_water),
                       CROSSCHAIN_STAT_LOAD(ipc, malformed_desc),
                       CROSSCHAIN_STAT_LOAD(ipc, wrong_owner_slice),
                       CROSSCHAIN_STAT_LOAD(ipc, hop_guard_rejects),
                       CROSSCHAIN_STAT_LOAD(ipc, shutdown_desc_drained),
                       CROSSCHAIN_STAT_LOAD(ipc, unsupported_mbuf));
                return;
        }
        printf("Cross-chain [%s]: mechanism=single-copy descriptor_conversion=yes "
               "DPDK->AF_XDP=%lu AF_XDP->DPDK=%lu packets=%lu bytes=%lu "
               "zero_copy=%lu copied=%lu copy_bytes=%lu failures=%lu "
               "ring_full=%lu no_buffer=%lu batches=%lu batch_packets=%lu; "
               "benchmark_DPDK->AF_XDP=%lu benchmark_AF_XDP->DPDK=%lu "
               "benchmark_packets=%lu benchmark_bytes=%lu "
               "benchmark_copied=%lu benchmark_copy_bytes=%lu; "
               "A2O=%lu/%lu bytes=%lu depth=%u high=%lu "
               "full=%lu desc=%lu mbuf=%lu drops=%lu; "
               "O2A=%lu/%lu bytes=%lu depth=%u high=%lu full=%lu desc=%lu "
               "frame=%lu reserve=%lu drops=%lu; malformed=%lu "
               "wrong_slice=%lu hop_reject=%lu shutdown_drained=%lu\n",
               crosschain_mode_name(ipc->mode),
               CROSSCHAIN_STAT_LOAD(ipc, dpdk_to_afxdp_handoffs),
               CROSSCHAIN_STAT_LOAD(ipc, afxdp_to_dpdk_handoffs),
               CROSSCHAIN_STAT_LOAD(ipc, handoff_packets),
               CROSSCHAIN_STAT_LOAD(ipc, handoff_bytes),
               CROSSCHAIN_STAT_LOAD(ipc, handoff_zero_copy_packets),
               CROSSCHAIN_STAT_LOAD(ipc, handoff_copy_packets),
               CROSSCHAIN_STAT_LOAD(ipc, handoff_copy_bytes),
               CROSSCHAIN_STAT_LOAD(ipc, handoff_failures),
               CROSSCHAIN_STAT_LOAD(ipc, handoff_ring_full),
               CROSSCHAIN_STAT_LOAD(ipc, handoff_no_buffer),
               CROSSCHAIN_STAT_LOAD(ipc, handoff_batch_count),
               CROSSCHAIN_STAT_LOAD(ipc, handoff_batch_packets),
               CROSSCHAIN_STAT_LOAD(ipc,
                                    benchmark_dpdk_to_afxdp_handoffs),
               CROSSCHAIN_STAT_LOAD(ipc,
                                    benchmark_afxdp_to_dpdk_handoffs),
               CROSSCHAIN_STAT_LOAD(ipc, benchmark_handoff_packets),
               CROSSCHAIN_STAT_LOAD(ipc, benchmark_handoff_bytes),
               CROSSCHAIN_STAT_LOAD(ipc, benchmark_handoff_copy_packets),
               CROSSCHAIN_STAT_LOAD(ipc, benchmark_handoff_copy_bytes),
               CROSSCHAIN_STAT_LOAD(ipc, a2o_enqueued),
               CROSSCHAIN_STAT_LOAD(ipc, a2o_dequeued),
               CROSSCHAIN_STAT_LOAD(ipc, a2o_bytes),
               rte_ring_count(ipc->afxdp_to_onvm),
               CROSSCHAIN_STAT_LOAD(ipc, a2o_ring_high_water),
               CROSSCHAIN_STAT_LOAD(ipc, a2o_ring_full),
               CROSSCHAIN_STAT_LOAD(ipc, a2o_desc_exhausted),
               CROSSCHAIN_STAT_LOAD(ipc, a2o_mbuf_exhausted),
               CROSSCHAIN_STAT_LOAD(ipc, a2o_import_drops),
               CROSSCHAIN_STAT_LOAD(ipc, o2a_enqueued),
               CROSSCHAIN_STAT_LOAD(ipc, o2a_dequeued),
               CROSSCHAIN_STAT_LOAD(ipc, o2a_bytes),
               rte_ring_count(ipc->onvm_to_afxdp),
               CROSSCHAIN_STAT_LOAD(ipc, o2a_ring_high_water),
               CROSSCHAIN_STAT_LOAD(ipc, o2a_ring_full),
               CROSSCHAIN_STAT_LOAD(ipc, o2a_desc_exhausted),
               CROSSCHAIN_STAT_LOAD(ipc, o2a_frame_exhausted),
               CROSSCHAIN_STAT_LOAD(ipc, o2a_frame_reserve_blocked),
               CROSSCHAIN_STAT_LOAD(ipc, o2a_import_drops),
               CROSSCHAIN_STAT_LOAD(ipc, malformed_desc),
               CROSSCHAIN_STAT_LOAD(ipc, wrong_owner_slice),
               CROSSCHAIN_STAT_LOAD(ipc, hop_guard_rejects),
               CROSSCHAIN_STAT_LOAD(ipc, shutdown_desc_drained));
}

static void
drain_direction(struct afxdp_manager_ctx *ctx, struct rte_ring *ring,
                enum afxdp_frame_state expected) {
        struct crosschain_ipc_ctx *ipc = ctx->crosschain;
        struct crosschain_desc *desc;

        while (rte_ring_dequeue(ring, (void **)&desc) == 0) {
                if (desc && desc_owner_matches(ctx, desc)) {
                        /* Transition and free route to the home slice. */
                        if (afxdp_frame_transition(ctx->xsk_socket,
                                                   desc->data_addr, expected,
                                                   AFXDP_FRAME_ALLOCATED))
                                afxdp_free_umem_frame(ctx->xsk_socket,
                                                      desc->data_addr);
                } else {
                        CROSSCHAIN_STAT_INC(ipc, wrong_owner_slice);
                }
                if (desc)
                        rte_mempool_put(ipc->desc_pool, desc);
                CROSSCHAIN_STAT_INC(ipc, shutdown_desc_drained);
        }
}

void
crosschain_ipc_cleanup(struct afxdp_manager_ctx *ctx) {
        struct crosschain_ipc_ctx *ipc;

        if (!ctx || !ctx->crosschain)
                return;
        ipc = ctx->crosschain;
        drain_direction(ctx, ipc->afxdp_to_onvm, AFXDP_FRAME_IPC_A2O);
        drain_direction(ctx, ipc->onvm_to_afxdp, AFXDP_FRAME_IPC_O2A);
        crosschain_print_stats(ctx, false);
#ifdef AFXDP_VALIDATION
        if (ctx->xsk_socket && ctx->xsk_socket->frame_validation) {
                for (uint32_t i = 0;
                     i < ctx->xsk_socket->slice_frame_count; i++) {
                        uint8_t state = __atomic_load_n(
                                &ctx->xsk_socket->frame_validation[i].state,
                                __ATOMIC_ACQUIRE);
                        if (state == AFXDP_FRAME_IPC_A2O ||
                            state == AFXDP_FRAME_IPC_O2A)
                                AFXDP_LOG_ERR("frame %u remains in IPC state %u",
                                              i, state);
                }
        }
#endif
        if (rte_ring_count(ipc->afxdp_to_onvm) != 0 ||
            rte_ring_count(ipc->onvm_to_afxdp) != 0 ||
            rte_mempool_avail_count(ipc->desc_pool) !=
                    AFXDP_IPC_DESC_POOL_SIZE)
                AFXDP_LOG_ERR("cross-chain cleanup conservation check failed");
        ctx->crosschain = NULL;
        free_ipc_resources(ipc);
}
