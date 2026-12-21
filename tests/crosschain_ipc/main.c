#include "onvm_crosschain_ipc.h"

#include "onvm_afxdp.h"
#include "onvm_afxdp_chain.h"
#include "onvm_combined_control.h"
#include "bench_packet.h"

#include <assert.h>
#include <pthread.h>
#include <rte_eal.h>
#include <rte_malloc.h>

#define TEST_FRAMES 16
#define TEST_HOLDERS 16
#define TEST_PAYLOAD 128
#define TEST_MTU_FRAME_DATA 1514
#define STRESS_COUNT 20000

struct fixture {
        struct afxdp_manager_ctx ctx;
        struct afxdp_umem_info umem;
        struct afxdp_socket_info xsk;
        struct afxdp_socket_info xsk_b; /* Slice B (Port 1), peer of xsk */
        struct afxdp_chain_ctx chain;
        struct crosschain_ipc_ctx *ipc;
        struct rte_ring *service_ring;
        struct rte_ring *native_ring;
        struct rte_ring *native_target_rings[3];
        struct rte_mempool *mbuf_pool;
        struct afxdp_pkt_holder holders[TEST_HOLDERS];
        void *buffer;
};

static struct fixture *active_fixture;
static unsigned fixture_id;
static uint16_t last_service;
static uint16_t last_native_target;
static bool service_ready = true;

uint32_t
afxdp_holder_alloc_burst(struct afxdp_chain_ctx *chain,
                         struct afxdp_pkt_holder **holders,
                         uint32_t count) {
        return rte_ring_dequeue_burst(chain->holder_free_ring,
                                      (void **)holders, count, NULL);
}

uint32_t
afxdp_holder_free_burst(struct afxdp_chain_ctx *chain,
                        struct afxdp_pkt_holder **holders,
                        uint32_t count) {
        return rte_ring_enqueue_burst(chain->holder_free_ring,
                                      (void **)holders, count, NULL);
}

static void
unique_name(char *name, size_t size, const char *prefix) {
        snprintf(name, size, "%s_%u", prefix, fixture_id);
}

bool
combined_onvm_service_ready(struct afxdp_manager_ctx *ctx,
                            uint16_t service_id) {
        (void)ctx;
        (void)service_id;
        return service_ready;
}

unsigned
combined_onvm_service_capacity(struct afxdp_manager_ctx *ctx,
                               uint16_t service_id) {
        (void)ctx;
        (void)service_id;
        return active_fixture && service_ready
                ? rte_ring_free_count(active_fixture->service_ring) : 0;
}

unsigned
combined_onvm_enqueue_service(struct afxdp_manager_ctx *ctx,
                              uint16_t service_id,
                              struct rte_mbuf **pkts, unsigned count) {
        unsigned sent;
        (void)ctx;
        last_service = service_id;
        if (!active_fixture || !service_ready)
                sent = 0;
        else
                sent = rte_ring_enqueue_burst(active_fixture->service_ring,
                                              (void **)pkts, count, NULL);
        for (unsigned i = sent; i < count; i++)
                rte_pktmbuf_free(pkts[i]);
        return sent;
}

unsigned
afxdp_native_inject_holders(struct afxdp_manager_ctx *ctx,
                            struct afxdp_pkt_holder **holders,
                            unsigned count, uint16_t target_position) {
        unsigned sent;
        last_native_target = target_position;
        sent = rte_ring_enqueue_burst(active_fixture->native_ring,
                                      (void **)holders, count, NULL);
        for (unsigned i = sent; i < count; i++) {
                afxdp_free_umem_frame(ctx->xsk_socket,
                                      holders[i]->desc.umem_addr);
                (void)afxdp_holder_free_burst(ctx->chain, &holders[i], 1);
        }
        return sent;
}

static struct rte_ring *
make_ring(const char *prefix, unsigned size, unsigned flags) {
        char name[64];
        unique_name(name, sizeof(name), prefix);
        return rte_ring_create(name, size, rte_socket_id(), flags);
}

static struct rte_mempool *
make_pool(const char *prefix, unsigned count, unsigned element_size) {
        char name[64];
        unique_name(name, sizeof(name), prefix);
        return rte_mempool_create(name, count, element_size, 0, 0,
                                  NULL, NULL, NULL, NULL,
                                  rte_socket_id(), 0);
}

static void
make_frame_pool(struct fixture *f, struct afxdp_socket_info *xsk,
                const char *prefix, bool reserve_first) {
        char name[64];
        struct rte_pktmbuf_extmem ext = {
                .buf_ptr = (uint8_t *)f->buffer + xsk->slice_byte_start,
                .buf_iova = RTE_BAD_IOVA,
                .buf_len = (size_t)xsk->slice_frame_count * AFXDP_FRAME_SIZE,
                .elt_size = AFXDP_FRAME_SIZE,
        };
        struct rte_mbuf *all[TEST_FRAMES];
        struct rte_mempool *pool;

        unique_name(name, sizeof(name), prefix);
        pool = rte_pktmbuf_pool_create_extbuf(name, xsk->slice_frame_count, 0,
                                              0, AFXDP_FRAME_SIZE,
                                              rte_socket_id(), &ext, 1);
        assert(pool != NULL);
        xsk->frame_pool = pool;
        xsk->frame_mbuf = calloc(xsk->slice_frame_count, sizeof(void *));
        assert(xsk->frame_mbuf != NULL);
        assert(rte_mempool_get_bulk(pool, (void **)all,
                                    xsk->slice_frame_count) == 0);
        for (unsigned i = 0; i < xsk->slice_frame_count; i++) {
                uint64_t frame = (uint64_t)((uint8_t *)all[i]->buf_addr -
                                            (uint8_t *)f->buffer);
                assert(frame % AFXDP_FRAME_SIZE == 0);
                xsk->frame_mbuf[(frame - xsk->slice_byte_start) /
                                AFXDP_FRAME_SIZE] = all[i];
        }
        for (unsigned i = reserve_first ? 1 : 0; i < xsk->slice_frame_count;
             i++)
                rte_mempool_put(pool, xsk->frame_mbuf[i]);
}

static void
free_frame_pool(struct afxdp_socket_info *xsk, bool reserved_first) {
        if (reserved_first)
                rte_mempool_put(xsk->frame_pool, xsk->frame_mbuf[0]);
        assert(rte_mempool_avail_count(xsk->frame_pool) ==
               xsk->slice_frame_count);
        rte_mempool_free(xsk->frame_pool);
        free(xsk->frame_mbuf);
        free(xsk->frame_validation);
}

static void
fixture_init(struct fixture *f) {
        char name[64];

        memset(f, 0, sizeof(*f));
        fixture_id++;
        f->buffer = rte_zmalloc("ipc_test_umem",
                                2 * TEST_FRAMES * AFXDP_FRAME_SIZE,
                                AFXDP_FRAME_SIZE);
        assert(f->buffer != NULL);
        f->umem.buffer = f->buffer;
        f->xsk.umem = &f->umem;
        f->xsk.role_name = "test-slice-a";
        f->xsk.slice_start = 0;
        f->xsk.slice_frame_count = TEST_FRAMES;
        f->xsk.slice_byte_start = 0;
        f->xsk.slice_byte_end = TEST_FRAMES * AFXDP_FRAME_SIZE;
        f->xsk.frame_validation = calloc(
                TEST_FRAMES, sizeof(*f->xsk.frame_validation));
        assert(f->xsk.frame_validation != NULL);
        /* Zero-copy allocators, as in the manager: one pinned mbuf per frame.
         * Slice A keeps frame 0 out of its allocator, as before. */
        make_frame_pool(f, &f->xsk, "ipc_test_frames_a", true);
        f->xsk_b.umem = &f->umem;
        f->xsk_b.role_name = "test-slice-b";
        f->xsk_b.slice_start = TEST_FRAMES;
        f->xsk_b.slice_frame_count = TEST_FRAMES;
        f->xsk_b.slice_byte_start = TEST_FRAMES * AFXDP_FRAME_SIZE;
        f->xsk_b.slice_byte_end = 2 * TEST_FRAMES * AFXDP_FRAME_SIZE;
        f->xsk_b.frame_validation = calloc(
                TEST_FRAMES, sizeof(*f->xsk_b.frame_validation));
        assert(f->xsk_b.frame_validation != NULL);
        make_frame_pool(f, &f->xsk_b, "ipc_test_frames_b", false);
        f->xsk.peer = &f->xsk_b;
        f->xsk_b.peer = &f->xsk;

        f->chain.chain_length = 1;
        f->chain.xsk = &f->xsk;
        f->chain.holder_pool = f->holders;
        f->chain.holder_pool_size = TEST_HOLDERS;
        f->chain.holder_free_ring = make_ring(
                "ipc_test_holders", TEST_HOLDERS * 2, RING_F_SC_DEQ);
        assert(f->chain.holder_free_ring != NULL);
        for (unsigned i = 0; i < TEST_HOLDERS; i++)
                assert(rte_ring_enqueue(f->chain.holder_free_ring,
                                        &f->holders[i]) == 0);

        f->service_ring = make_ring("ipc_test_service", 8,
                                    RING_F_EXACT_SZ | RING_F_SC_DEQ);
        f->native_ring = make_ring("ipc_test_native", 8,
                                   RING_F_EXACT_SZ | RING_F_SC_DEQ);
        assert(f->service_ring && f->native_ring);
        for (unsigned i = 0; i < 3; i++) {
                f->native_target_rings[i] = make_ring(
                        i == 0 ? "ipc_nf0" : i == 1 ? "ipc_nf1" : "ipc_nf2",
                        8, RING_F_EXACT_SZ | RING_F_SC_DEQ);
                assert(f->native_target_rings[i] != NULL);
                f->chain.chain_order[i] = (uint16_t)i;
                f->chain.nfs[i].rx_ring = f->native_target_rings[i];
                f->chain.nfs[i].active = true;
        }

        unique_name(name, sizeof(name), "ipc_test_mbuf");
        f->mbuf_pool = rte_pktmbuf_pool_create(
                name, 31, 0, 0, RTE_MBUF_DEFAULT_BUF_SIZE, rte_socket_id());
        assert(f->mbuf_pool != NULL);

        f->ipc = calloc(1, sizeof(*f->ipc));
        assert(f->ipc != NULL);
        f->ipc->a2o_eventfd = -1;
        f->ipc->o2a_eventfd = -1;
        f->ipc->mode = CROSSCHAIN_MODE_BIDIR;
        f->ipc->a2o_rule = (struct crosschain_rule) {
                .enabled = true, .source_stage = 0, .target_stage = 2,
        };
        f->ipc->o2a_rule = (struct crosschain_rule) {
                .enabled = true, .source_stage = 1, .target_stage = 0,
        };
        f->ipc->afxdp_to_onvm = make_ring(
                "ipc_test_a2o", AFXDP_IPC_RING_SIZE,
                RING_F_SP_ENQ | RING_F_SC_DEQ | RING_F_EXACT_SZ);
        f->ipc->onvm_to_afxdp = make_ring(
                "ipc_test_o2a", AFXDP_IPC_RING_SIZE,
                RING_F_SP_ENQ | RING_F_SC_DEQ | RING_F_EXACT_SZ);
        f->ipc->desc_pool = make_pool(
                "ipc_test_desc", AFXDP_IPC_DESC_POOL_SIZE,
                sizeof(struct crosschain_desc));
        assert(f->ipc->afxdp_to_onvm && f->ipc->onvm_to_afxdp &&
               f->ipc->desc_pool);

        f->ctx.umem = &f->umem;
        f->ctx.xsk_socket = &f->xsk;
        f->ctx.chain = &f->chain;
        f->ctx.dpdk_mempool = f->mbuf_pool;
        f->ctx.crosschain = f->ipc;
        f->ctx.cfg.combined_mode = true;
        f->ctx.cfg.onvm_chain_length = 3;
        active_fixture = f;
        last_service = 0;
        last_native_target = UINT16_MAX;
        service_ready = true;
}

static void
fixture_cleanup(struct fixture *f) {
        struct rte_mbuf *mbuf = NULL;
        struct afxdp_pkt_holder *holder = NULL;

        while (rte_ring_dequeue(f->service_ring, (void **)&mbuf) == 0)
                rte_pktmbuf_free(mbuf);
        while (rte_ring_dequeue(f->native_ring, (void **)&holder) == 0) {
                afxdp_free_umem_frame(&f->xsk, holder->desc.umem_addr);
                (void)afxdp_holder_free_burst(&f->chain, &holder, 1);
        }
        if (f->ctx.crosschain)
                crosschain_ipc_cleanup(&f->ctx);
        rte_ring_free(f->service_ring);
        rte_ring_free(f->native_ring);
        for (unsigned i = 0; i < 3; i++)
                rte_ring_free(f->native_target_rings[i]);
        rte_mempool_free(f->mbuf_pool);
        rte_ring_free(f->chain.holder_free_ring);
        free_frame_pool(&f->xsk, true);
        free_frame_pool(&f->xsk_b, false);
        rte_free(f->buffer);
        active_fixture = NULL;
}

static void
fill_pattern(void *data, unsigned length, uint8_t seed) {
        uint8_t *bytes = data;
        for (unsigned i = 0; i < length; i++)
                bytes[i] = (uint8_t)(seed + i);
}

static void
mark_benchmark_packet(void *data) {
        uint8_t *bytes = data;
        uint16_t ether_type = htons(BENCH_ETHERTYPE);
        uint32_t magic = htonl(BENCH_MAGIC);

        memcpy(bytes + 12, &ether_type, sizeof(ether_type));
        memcpy(bytes + 14, &magic, sizeof(magic));
}

static struct afxdp_pkt_holder *
make_native_packet(struct fixture *f, uint32_t length, bool headroom,
                   uint8_t seed) {
        struct afxdp_pkt_holder *holder = NULL;
        uint64_t frame = afxdp_alloc_umem_frame(&f->xsk);
        uint64_t data_addr;

        assert(frame != AFXDP_INVALID_UMEM_FRAME);
        data_addr = frame + (headroom ? XDP_PACKET_HEADROOM : 0);
        assert(afxdp_holder_alloc_burst(&f->chain, &holder, 1) == 1);
        fill_pattern((uint8_t *)f->buffer + data_addr, length, seed);
        holder->desc.umem_addr = data_addr;
        holder->desc.len = length;
        holder->meta.action = AFXDP_NF_ACTION_NEXT;
        holder->meta.chain_index = 0;
        holder->meta.destination = 0;
        holder->meta.flags = 0;
        assert(afxdp_frame_transition(&f->xsk, data_addr,
                                      AFXDP_FRAME_ALLOCATED,
                                      AFXDP_FRAME_NATIVE_NF));
        return holder;
}

static struct rte_mbuf *
make_mbuf(struct fixture *f, uint32_t length, uint8_t seed) {
        struct rte_mbuf *mbuf = rte_pktmbuf_alloc(f->mbuf_pool);
        void *data;
        assert(mbuf != NULL);
        data = rte_pktmbuf_append(mbuf, (uint16_t)length);
        assert(data != NULL);
        fill_pattern(data, length, seed);
        mbuf->port = 1;
        memset(onvm_get_pkt_meta(mbuf), 0, sizeof(struct onvm_pkt_meta));
        onvm_get_pkt_meta(mbuf)->action = ONVM_NF_ACTION_NEXT;
        return mbuf;
}

/* A Slice-B frame presented as its own pinned mbuf (Port-1 RX in zero copy). */
static struct rte_mbuf *
make_umem_mbuf(struct fixture *f, uint32_t length, uint8_t seed) {
        uint64_t frame = afxdp_alloc_umem_frame(&f->xsk_b);
        struct rte_mbuf *mbuf;

        assert(frame != AFXDP_INVALID_UMEM_FRAME);
        assert(afxdp_frame_transition(&f->xsk_b, frame, AFXDP_FRAME_ALLOCATED,
                                      AFXDP_FRAME_DPDK_OWNED));
        mbuf = afxdp_frame_mbuf(&f->xsk_b, frame);
        assert(mbuf != NULL);
        rte_pktmbuf_reset(mbuf);
        mbuf->data_off = XDP_PACKET_HEADROOM;
        mbuf->data_len = (uint16_t)length;
        mbuf->pkt_len = length;
        fill_pattern(rte_pktmbuf_mtod(mbuf, void *), length, seed);
        mbuf->port = 1;
        memset(onvm_get_pkt_meta(mbuf), 0, sizeof(struct onvm_pkt_meta));
        onvm_get_pkt_meta(mbuf)->action = ONVM_NF_ACTION_NEXT;
        return mbuf;
}

static void
test_a2o_happy(bool headroom, uint32_t length) {
        struct fixture f;
        struct afxdp_pkt_holder *holder;
        struct rte_mbuf *mbuf = NULL;
        unsigned free_frames;
        uint64_t data_addr;
        uint8_t expected[TEST_MTU_FRAME_DATA];

        fixture_init(&f);
        assert(length <= sizeof(expected));
        fill_pattern(expected, length, headroom ? 31 : 11);
        free_frames = afxdp_frames_available(&f.xsk);
        holder = make_native_packet(&f, length, headroom,
                                    headroom ? 31 : 11);
        mark_benchmark_packet(expected);
        mark_benchmark_packet((uint8_t *)f.buffer + holder->desc.umem_addr);
        data_addr = holder->desc.umem_addr;
        assert(crosschain_export_a2o(&f.ctx, 0, &holder, 1) == 1);
        assert(rte_ring_count(f.ipc->afxdp_to_onvm) == 1);
        assert(afxdp_frames_available(&f.xsk) == free_frames - 1);
        assert(rte_mempool_avail_count(f.ipc->desc_pool) ==
               AFXDP_IPC_DESC_POOL_SIZE - 1);
        assert(crosschain_import_a2o(&f.ctx, 1) == 1);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats,
                                  afxdp_to_dpdk_handoffs) == 1);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats,
                                  dpdk_to_afxdp_handoffs) == 0);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, handoff_packets) == 1);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, handoff_bytes) == length);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats,
                                  handoff_zero_copy_packets) == 1);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats,
                                  handoff_copy_packets) == 0);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats,
                                  handoff_copy_bytes) == 0);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, handoff_failures) == 0);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, handoff_batch_count) == 1);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, handoff_batch_packets) == 1);
        assert(AFXDP_COUNTER_LOAD(
                       &f.ipc->stats,
                       benchmark_afxdp_to_dpdk_handoffs) == 1);
        assert(AFXDP_COUNTER_LOAD(
                       &f.ipc->stats,
                       benchmark_dpdk_to_afxdp_handoffs) == 0);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats,
                                  benchmark_handoff_packets) == 1);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats,
                                  benchmark_handoff_bytes) == length);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats,
                                  benchmark_handoff_copy_packets) == 0);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats,
                                  benchmark_handoff_copy_bytes) == 0);
        assert(rte_ring_dequeue(f.service_ring, (void **)&mbuf) == 0);
        assert(last_service == 2);
        assert(onvm_get_pkt_meta(mbuf)->chain_index == 2);
        assert(mbuf->port == 0);
        assert(onvm_get_pkt_meta(mbuf)->flags &
               ONVM_PKT_FLAG_CROSSCHAIN_DONE);
        assert(rte_pktmbuf_pkt_len(mbuf) == length);
        assert(memcmp(rte_pktmbuf_mtod(mbuf, const void *), expected,
                      length) == 0);
        /* Zero copy: the ONVM mbuf IS the frame; the payload never moved. */
        assert(mbuf == afxdp_frame_mbuf(&f.xsk, data_addr));
        assert(rte_pktmbuf_mtod(mbuf, uint8_t *) ==
               (uint8_t *)f.buffer + data_addr);
        assert(mbuf->nb_segs == 1 && RTE_MBUF_HAS_PINNED_EXTBUF(mbuf));
        assert(afxdp_frames_available(&f.xsk) == free_frames - 1);
        assert(rte_mempool_avail_count(f.ipc->desc_pool) ==
               AFXDP_IPC_DESC_POOL_SIZE);
        rte_pktmbuf_free(mbuf); /* an NF drop returns the frame to its pool */
        assert(afxdp_frames_available(&f.xsk) == free_frames);
        fixture_cleanup(&f);
}

static void
test_a2o_ring_full(void) {
        struct fixture f;
        struct crosschain_desc *sentinels[AFXDP_IPC_RING_SIZE];
        struct afxdp_pkt_holder *holder;
        unsigned free_frames;

        fixture_init(&f);
        for (unsigned i = 0; i < AFXDP_IPC_RING_SIZE; i++) {
                assert(rte_mempool_get(f.ipc->desc_pool,
                                      (void **)&sentinels[i]) == 0);
                assert(rte_ring_enqueue(f.ipc->afxdp_to_onvm,
                                        sentinels[i]) == 0);
        }
        free_frames = afxdp_frames_available(&f.xsk);
        holder = make_native_packet(&f, TEST_PAYLOAD, false, 7);
        assert(crosschain_export_a2o(&f.ctx, 0, &holder, 1) == 0);
        assert(afxdp_frames_available(&f.xsk) == free_frames);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, a2o_ring_full) == 1);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, handoff_failures) == 1);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, handoff_ring_full) == 1);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, handoff_no_buffer) == 0);
        for (unsigned i = 0; i < AFXDP_IPC_RING_SIZE; i++) {
                struct crosschain_desc *desc = NULL;
                assert(rte_ring_dequeue(f.ipc->afxdp_to_onvm,
                                        (void **)&desc) == 0);
                rte_mempool_put(f.ipc->desc_pool, desc);
        }
        fixture_cleanup(&f);
}

/* Zero copy needs no mbuf allocation; A2O backpressure comes from the
 * target service ring only, and the descriptor waits in the IPC ring. */
static void
test_a2o_service_backpressure(void) {
        struct fixture f;
        struct afxdp_pkt_holder *holder;
        struct rte_mbuf *fillers[8];
        unsigned filled = 0;

        fixture_init(&f);
        holder = make_native_packet(&f, TEST_PAYLOAD, false, 9);
        assert(crosschain_export_a2o(&f.ctx, 0, &holder, 1) == 1);
        while (rte_ring_free_count(f.service_ring) > 0) {
                fillers[filled] = rte_pktmbuf_alloc(f.mbuf_pool);
                assert(fillers[filled] != NULL);
                assert(rte_ring_enqueue(f.service_ring, fillers[filled]) == 0);
                filled++;
        }
        assert(crosschain_import_a2o(&f.ctx, 1) == 0);
        assert(rte_ring_count(f.ipc->afxdp_to_onvm) == 1);
        for (unsigned i = 0; i < filled; i++) {
                struct rte_mbuf *m = NULL;
                assert(rte_ring_dequeue(f.service_ring, (void **)&m) == 0);
                rte_pktmbuf_free(m);
        }
        assert(crosschain_import_a2o(&f.ctx, 1) == 1);
        fixture_cleanup(&f);
}

static void
test_descriptor_exhaustion(void) {
        struct fixture f;
        struct crosschain_desc *held[AFXDP_IPC_DESC_POOL_SIZE];
        struct afxdp_pkt_holder *holder;
        struct rte_mbuf *mbuf;
        unsigned free_frames;
        unsigned free_b;

        fixture_init(&f);
        for (unsigned i = 0; i < AFXDP_IPC_DESC_POOL_SIZE; i++)
                assert(rte_mempool_get(f.ipc->desc_pool,
                                      (void **)&held[i]) == 0);
        assert(rte_mempool_avail_count(f.ipc->desc_pool) == 0);

        free_frames = afxdp_frames_available(&f.xsk);
        holder = make_native_packet(&f, TEST_PAYLOAD, false, 41);
        assert(crosschain_export_a2o(&f.ctx, 0, &holder, 1) == 0);
        assert(afxdp_frames_available(&f.xsk) == free_frames);
        assert(rte_ring_count(f.chain.holder_free_ring) == TEST_HOLDERS);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, a2o_desc_exhausted) == 1);

        free_b = afxdp_frames_available(&f.xsk_b);
        mbuf = make_umem_mbuf(&f, TEST_PAYLOAD, 42);
        assert(crosschain_export_o2a(&f.ctx, 1, &mbuf, 1) == 0);
        assert(afxdp_frames_available(&f.xsk) == free_frames);
        assert(afxdp_frames_available(&f.xsk_b) == free_b);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, o2a_desc_exhausted) == 1);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, handoff_failures) == 2);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, handoff_no_buffer) == 2);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, handoff_ring_full) == 0);

        for (unsigned i = 0; i < AFXDP_IPC_DESC_POOL_SIZE; i++)
                rte_mempool_put(f.ipc->desc_pool, held[i]);
        assert(rte_mempool_avail_count(f.ipc->desc_pool) ==
               AFXDP_IPC_DESC_POOL_SIZE);
        fixture_cleanup(&f);
}

static void
test_o2a_holder_backpressure(void) {
        struct fixture f;
        struct afxdp_pkt_holder *held[TEST_HOLDERS];
        struct rte_mbuf *mbuf;
        unsigned desc_available;

        fixture_init(&f);
        mbuf = make_umem_mbuf(&f, TEST_PAYLOAD, 43);
        assert(crosschain_export_o2a(&f.ctx, 1, &mbuf, 1) == 1);
        desc_available = rte_mempool_avail_count(f.ipc->desc_pool);
        assert(afxdp_holder_alloc_burst(&f.chain, held, TEST_HOLDERS) ==
               TEST_HOLDERS);
        assert(crosschain_import_o2a(&f.ctx, 1) == 0);
        assert(rte_ring_count(f.ipc->onvm_to_afxdp) == 1);
        assert(rte_mempool_avail_count(f.ipc->desc_pool) == desc_available);
        assert(afxdp_holder_free_burst(&f.chain, held, TEST_HOLDERS) ==
               TEST_HOLDERS);
        assert(crosschain_import_o2a(&f.ctx, 1) == 1);
        assert(rte_ring_count(f.ipc->onvm_to_afxdp) == 0);
        fixture_cleanup(&f);
}

static void
test_o2a_happy_and_midchain(uint32_t length) {
        struct fixture f;
        struct rte_mbuf *mbuf;
        struct afxdp_pkt_holder *holder = NULL;
        unsigned free_frames;
        unsigned free_b;
        uint64_t data_addr;
        uint8_t expected[TEST_MTU_FRAME_DATA];

        fixture_init(&f);
        f.chain.chain_length = 3;
        f.ipc->o2a_rule.target_stage = 1;
        assert(length <= sizeof(expected));
        fill_pattern(expected, length, 55);
        free_frames = afxdp_frames_available(&f.xsk);
        free_b = afxdp_frames_available(&f.xsk_b);
        mbuf = make_umem_mbuf(&f, length, 55);
        mark_benchmark_packet(expected);
        mark_benchmark_packet(rte_pktmbuf_mtod(mbuf, void *));
        data_addr = (uint64_t)(rte_pktmbuf_mtod(mbuf, uint8_t *) -
                               (uint8_t *)f.buffer);
        assert(crosschain_export_o2a(&f.ctx, 1, &mbuf, 1) == 1);
        /* Zero copy borrows no Slice-A frame; the Slice-B frame travels on. */
        assert(afxdp_frames_available(&f.xsk) == free_frames);
        assert(afxdp_frames_available(&f.xsk_b) == free_b - 1);
        assert(crosschain_import_o2a(&f.ctx, 1) == 1);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats,
                                  dpdk_to_afxdp_handoffs) == 1);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats,
                                  afxdp_to_dpdk_handoffs) == 0);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, handoff_packets) == 1);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, handoff_bytes) == length);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats,
                                  handoff_zero_copy_packets) == 1);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats,
                                  handoff_copy_packets) == 0);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats,
                                  handoff_copy_bytes) == 0);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, unsupported_mbuf) == 0);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, handoff_failures) == 0);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, handoff_batch_count) == 1);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, handoff_batch_packets) == 1);
        assert(AFXDP_COUNTER_LOAD(
                       &f.ipc->stats,
                       benchmark_dpdk_to_afxdp_handoffs) == 1);
        assert(AFXDP_COUNTER_LOAD(
                       &f.ipc->stats,
                       benchmark_afxdp_to_dpdk_handoffs) == 0);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats,
                                  benchmark_handoff_packets) == 1);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats,
                                  benchmark_handoff_bytes) == length);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats,
                                  benchmark_handoff_copy_packets) == 0);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats,
                                  benchmark_handoff_copy_bytes) == 0);
        assert(last_native_target == 1);
        assert(rte_ring_dequeue(f.native_ring, (void **)&holder) == 0);
        assert(holder->meta.chain_index == 1);
        assert(holder->meta.flags & AFXDP_PKT_FLAG_CROSSCHAIN_DONE);
        /* Identity: the native holder names the very bytes the NF had. */
        assert(holder->desc.umem_addr == data_addr);
        assert(memcmp((uint8_t *)f.buffer + holder->desc.umem_addr,
                      expected, length) == 0);
        /* Native free (e.g. Port 0 TX completion) goes home to Pool B. */
        afxdp_free_umem_frame(&f.xsk, holder->desc.umem_addr);
        (void)afxdp_holder_free_burst(&f.chain, &holder, 1);
        assert(afxdp_frames_available(&f.xsk) == free_frames);
        assert(afxdp_frames_available(&f.xsk_b) == free_b);
        fixture_cleanup(&f);
}

static void
test_o2a_ring_full_and_reserve(void) {
        struct fixture f;
        struct crosschain_desc *sentinels[AFXDP_IPC_RING_SIZE];
        struct rte_mbuf *mbuf;
        uint64_t held[TEST_FRAMES];
        unsigned held_count = 0;
        unsigned free_frames;

        fixture_init(&f);
        for (unsigned i = 0; i < AFXDP_IPC_RING_SIZE; i++) {
                assert(rte_mempool_get(f.ipc->desc_pool,
                                      (void **)&sentinels[i]) == 0);
                assert(rte_ring_enqueue(f.ipc->onvm_to_afxdp,
                                        sentinels[i]) == 0);
        }
        free_frames = afxdp_frames_available(&f.xsk_b);
        mbuf = make_umem_mbuf(&f, TEST_PAYLOAD, 3);
        assert(crosschain_export_o2a(&f.ctx, 1, &mbuf, 1) == 0);
        /* the refused packet's frame went straight back to its pool */
        assert(afxdp_frames_available(&f.xsk_b) == free_frames);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, o2a_ring_full) == 1);
        for (unsigned i = 0; i < AFXDP_IPC_RING_SIZE; i++) {
                struct crosschain_desc *desc = NULL;
                assert(rte_ring_dequeue(f.ipc->onvm_to_afxdp,
                                        (void **)&desc) == 0);
                rte_mempool_put(f.ipc->desc_pool, desc);
        }

        while (afxdp_frames_available(&f.xsk) >
               AFXDP_IPC_SLICE_A_FREE_RESERVE) {
                held[held_count] = afxdp_alloc_umem_frame(&f.xsk);
                assert(held[held_count] != AFXDP_INVALID_UMEM_FRAME);
                held_count++;
        }
        /* Zero copy needs no Slice-A frame: the hardware-RX reserve of
         * Slice A cannot block O2A any more. */
        mbuf = make_umem_mbuf(&f, TEST_PAYLOAD, 4);
        assert(crosschain_export_o2a(&f.ctx, 1, &mbuf, 1) == 1);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats,
                                  o2a_frame_reserve_blocked) == 0);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, handoff_failures) == 1);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, handoff_ring_full) == 1);
        assert(crosschain_import_o2a(&f.ctx, 1) == 1);
        for (unsigned i = 0; i < held_count; i++)
                afxdp_free_umem_frame(&f.xsk, held[i]);
        fixture_cleanup(&f);
}

/* Every shape one AF_XDP descriptor cannot carry is refused, never copied. */
static void
test_zero_copy_guard(void) {
        struct fixture f;
        struct rte_mbuf *m;
        struct rte_mbuf *other;
        struct rte_mbuf *clone;
        struct rte_mempool *clones;
        char name[64];
        uint64_t addr = 0;

        fixture_init(&f);
        unique_name(name, sizeof(name), "ipc_test_clones");
        clones = rte_pktmbuf_pool_create(name, 7, 0, 0, 0, rte_socket_id());
        assert(clones != NULL);
        m = make_umem_mbuf(&f, TEST_PAYLOAD, 5);
        assert(afxdp_zc_mbuf_to_frame(&f.xsk, m, &addr) == 0);
        assert((uint8_t *)f.buffer + addr == rte_pktmbuf_mtod(m, uint8_t *));
        /* also through the peer socket */
        assert(afxdp_zc_mbuf_to_frame(&f.xsk_b, m, &addr) == 0);
        /* header push inside the frame stays zero copy */
        assert(rte_pktmbuf_prepend(m, 14) != NULL);
        assert(afxdp_zc_mbuf_to_frame(&f.xsk, m, &addr) == 0);
        assert((uint8_t *)f.buffer + addr == rte_pktmbuf_mtod(m, uint8_t *));
        rte_pktmbuf_adj(m, 14);

        rte_mbuf_refcnt_update(m, 1);
        assert(afxdp_zc_mbuf_to_frame(&f.xsk, m, &addr) == -EBUSY);
        rte_mbuf_refcnt_update(m, -1);
        clone = rte_pktmbuf_clone(m, clones);
        assert(clone != NULL);
        assert(afxdp_zc_mbuf_to_frame(&f.xsk, m, &addr) == -ENOTSUP);
        assert(afxdp_zc_mbuf_to_frame(&f.xsk, clone, &addr) != 0);
        rte_pktmbuf_free(clone);
        assert(afxdp_zc_mbuf_to_frame(&f.xsk, m, &addr) == 0);
        other = make_umem_mbuf(&f, TEST_PAYLOAD, 6);
        assert(rte_pktmbuf_chain(m, other) == 0);
        assert(afxdp_zc_mbuf_to_frame(&f.xsk, m, &addr) == -EMLINK);
        m->next = NULL;
        m->nb_segs = 1;
        m->pkt_len = m->data_len;
        rte_pktmbuf_free(other);
        m->pkt_len = m->data_len + 1;
        assert(afxdp_zc_mbuf_to_frame(&f.xsk, m, &addr) == -ERANGE);
        m->pkt_len = m->data_len;
        other = rte_pktmbuf_alloc(f.mbuf_pool); /* ordinary heap mbuf */
        assert(other != NULL && rte_pktmbuf_append(other, 64) != NULL);
        assert(afxdp_zc_mbuf_to_frame(&f.xsk, other, &addr) == -ENOTSUP);
        rte_pktmbuf_free(other);
        rte_pktmbuf_free(m);
        rte_mempool_free(clones);
        fixture_cleanup(&f);
}

/* An mbuf that is not a UMEM frame's own mbuf is refused at O2A and freed:
 * counted as unsupported, never copied, no frame borrowed. */
static void
test_o2a_non_umem_mbuf_refused(void) {
        struct fixture f;
        struct rte_mbuf *mbuf;
        unsigned heap_free;
        unsigned free_a;

        fixture_init(&f);
        heap_free = rte_mempool_avail_count(f.mbuf_pool);
        free_a = afxdp_frames_available(&f.xsk);
        mbuf = make_mbuf(&f, TEST_PAYLOAD, 8);
        assert(crosschain_export_o2a(&f.ctx, 1, &mbuf, 1) == 0);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, unsupported_mbuf) == 1);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, handoff_zero_copy_packets) == 0);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, handoff_copy_packets) == 0);
        assert(rte_ring_count(f.ipc->onvm_to_afxdp) == 0);
        assert(rte_mempool_avail_count(f.mbuf_pool) == heap_free);
        assert(afxdp_frames_available(&f.xsk) == free_a);
        fixture_cleanup(&f);
}

static void
test_wrong_slice_and_hop_guard(void) {
        struct fixture f;
        struct crosschain_desc *desc;
        struct afxdp_pkt_holder native = { 0 };
        struct rte_mbuf *mbuf;
        unsigned free_frames;

        fixture_init(&f);
        assert(rte_mempool_get(f.ipc->desc_pool, (void **)&desc) == 0);
        *desc = (struct crosschain_desc) {
                .data_addr = (uint64_t)AFXDP_SLICE_B_START * AFXDP_FRAME_SIZE,
                .len = TEST_PAYLOAD,
                .target_stage = 2,
                .direction = CROSSCHAIN_AFXDP_TO_ONVM,
                .hop_count = 1,
                .owner_slice = CROSSCHAIN_OWNER_SLICE_A,
        };
        free_frames = afxdp_frames_available(&f.xsk);
        assert(rte_ring_enqueue(f.ipc->afxdp_to_onvm, desc) == 0);
        assert(crosschain_import_a2o(&f.ctx, 1) == 0);
        assert(afxdp_frames_available(&f.xsk) == free_frames);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, wrong_owner_slice) == 1);

        native.meta.action = AFXDP_NF_ACTION_NEXT;
        native.meta.flags = AFXDP_PKT_FLAG_CROSSCHAIN_DONE;
        assert(!crosschain_should_a2o(&f.ctx, 0, &native));
        mbuf = make_mbuf(&f, TEST_PAYLOAD, 1);
        onvm_get_pkt_meta(mbuf)->flags = ONVM_PKT_FLAG_CROSSCHAIN_DONE;
        assert(!crosschain_should_o2a(&f.ctx, 1, mbuf));
        rte_pktmbuf_free(mbuf);
        fixture_cleanup(&f);
}

static void
test_descriptor_hop_guard(void) {
        struct fixture f;
        struct crosschain_desc *desc;
        uint64_t frame;
        unsigned free_frames;

        fixture_init(&f);
        free_frames = afxdp_frames_available(&f.xsk);
        frame = afxdp_alloc_umem_frame(&f.xsk);
        assert(frame != AFXDP_INVALID_UMEM_FRAME);
        assert(afxdp_frame_transition(&f.xsk, frame,
                                      AFXDP_FRAME_ALLOCATED,
                                      AFXDP_FRAME_NATIVE_NF));
        assert(afxdp_frame_transition(&f.xsk, frame,
                                      AFXDP_FRAME_NATIVE_NF,
                                      AFXDP_FRAME_IPC_A2O));
        assert(rte_mempool_get(f.ipc->desc_pool, (void **)&desc) == 0);
        *desc = (struct crosschain_desc) {
                .data_addr = frame,
                .len = TEST_PAYLOAD,
                .target_stage = 2,
                .direction = CROSSCHAIN_AFXDP_TO_ONVM,
                .hop_count = 2,
                .owner_slice = CROSSCHAIN_OWNER_SLICE_A,
        };
        assert(rte_ring_enqueue(f.ipc->afxdp_to_onvm, desc) == 0);
        assert(crosschain_import_a2o(&f.ctx, 1) == 0);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, malformed_desc) == 1);
        assert(AFXDP_COUNTER_LOAD(&f.ipc->stats, hop_guard_rejects) == 1);
        assert(afxdp_frames_available(&f.xsk) == free_frames);
        assert(rte_mempool_avail_count(f.ipc->desc_pool) ==
               AFXDP_IPC_DESC_POOL_SIZE);
        fixture_cleanup(&f);
}

static void
test_shutdown_drain(void) {
        struct fixture f;
        struct crosschain_desc *a2o;
        struct crosschain_desc *o2a;
        uint64_t frame_a;
        uint64_t frame_o;
        unsigned free_frames;

        fixture_init(&f);
        free_frames = afxdp_frames_available(&f.xsk);
        frame_a = afxdp_alloc_umem_frame(&f.xsk);
        frame_o = afxdp_alloc_umem_frame(&f.xsk);
        assert(afxdp_frame_transition(&f.xsk, frame_a,
                                      AFXDP_FRAME_ALLOCATED,
                                      AFXDP_FRAME_NATIVE_NF));
        assert(afxdp_frame_transition(&f.xsk, frame_a,
                                      AFXDP_FRAME_NATIVE_NF,
                                      AFXDP_FRAME_IPC_A2O));
        assert(afxdp_frame_transition(&f.xsk, frame_o,
                                      AFXDP_FRAME_ALLOCATED,
                                      AFXDP_FRAME_IPC_O2A));
        assert(rte_mempool_get(f.ipc->desc_pool, (void **)&a2o) == 0);
        assert(rte_mempool_get(f.ipc->desc_pool, (void **)&o2a) == 0);
        *a2o = (struct crosschain_desc) {
                .data_addr = frame_a,
                .len = TEST_PAYLOAD,
                .direction = CROSSCHAIN_AFXDP_TO_ONVM,
                .owner_slice = CROSSCHAIN_OWNER_SLICE_A,
                .hop_count = 1,
        };
        *o2a = (struct crosschain_desc) {
                .data_addr = frame_o,
                .len = TEST_PAYLOAD,
                .direction = CROSSCHAIN_ONVM_TO_AFXDP,
                .owner_slice = CROSSCHAIN_OWNER_SLICE_A,
                .hop_count = 1,
        };
        assert(rte_ring_enqueue(f.ipc->afxdp_to_onvm, a2o) == 0);
        assert(rte_ring_enqueue(f.ipc->onvm_to_afxdp, o2a) == 0);
        crosschain_ipc_cleanup(&f.ctx);
        assert(f.ctx.crosschain == NULL);
        assert(afxdp_frames_available(&f.xsk) == free_frames);
        fixture_cleanup(&f);
}

struct stress_ctx {
        struct rte_ring *ring;
        struct rte_mempool *pool;
        uint64_t errors;
};

static void *
stress_producer(void *arg) {
        struct stress_ctx *ctx = arg;
        for (uint32_t i = 0; i < STRESS_COUNT; i++) {
                struct crosschain_desc *desc = NULL;
                while (rte_mempool_get(ctx->pool, (void **)&desc) != 0)
                        rte_pause();
                desc->reserved = i;
                while (rte_ring_enqueue(ctx->ring, desc) != 0)
                        rte_pause();
        }
        return NULL;
}

static void *
stress_consumer(void *arg) {
        struct stress_ctx *ctx = arg;
        for (uint32_t i = 0; i < STRESS_COUNT; i++) {
                struct crosschain_desc *desc = NULL;
                while (rte_ring_dequeue(ctx->ring, (void **)&desc) != 0)
                        rte_pause();
                if (desc->reserved != i)
                        __atomic_fetch_add(&ctx->errors, 1, __ATOMIC_RELAXED);
                rte_mempool_put(ctx->pool, desc);
        }
        return NULL;
}

static void
test_spsc_stress(void) {
        struct stress_ctx ctx = { 0 };
        pthread_t producer;
        pthread_t consumer;
        char name[64];

        fixture_id++;
        ctx.ring = make_ring("ipc_stress_ring", AFXDP_IPC_RING_SIZE,
                             RING_F_SP_ENQ | RING_F_SC_DEQ |
                             RING_F_EXACT_SZ);
        unique_name(name, sizeof(name), "ipc_stress_pool");
        ctx.pool = rte_mempool_create(
                name, AFXDP_IPC_DESC_POOL_SIZE,
                sizeof(struct crosschain_desc), 0, 0,
                NULL, NULL, NULL, NULL, rte_socket_id(), 0);
        assert(ctx.ring && ctx.pool);
        assert(pthread_create(&producer, NULL, stress_producer, &ctx) == 0);
        assert(pthread_create(&consumer, NULL, stress_consumer, &ctx) == 0);
        assert(pthread_join(producer, NULL) == 0);
        assert(pthread_join(consumer, NULL) == 0);
        assert(ctx.errors == 0);
        assert(rte_ring_count(ctx.ring) == 0);
        assert(rte_mempool_avail_count(ctx.pool) ==
               AFXDP_IPC_DESC_POOL_SIZE);
        rte_ring_free(ctx.ring);
        rte_mempool_free(ctx.pool);
}

int
main(int argc, char **argv) {
        int eal_args = rte_eal_init(argc, argv);
        assert(eal_args >= 0);

        test_a2o_happy(false, TEST_PAYLOAD);
        test_a2o_happy(true, TEST_PAYLOAD);
        /* A 1500-byte IP MTU occupies 1514 bytes in UMEM (FCS is on wire). */
        test_a2o_happy(true, TEST_MTU_FRAME_DATA);
        test_a2o_ring_full();
        test_a2o_service_backpressure();
        test_descriptor_exhaustion();
        test_o2a_holder_backpressure();
        test_o2a_happy_and_midchain(TEST_PAYLOAD);
        test_o2a_happy_and_midchain(TEST_MTU_FRAME_DATA);
        test_o2a_ring_full_and_reserve();
        test_zero_copy_guard();
        test_o2a_non_umem_mbuf_refused();
        test_wrong_slice_and_hop_guard();
        test_descriptor_hop_guard();
        test_shutdown_drain();
        test_spsc_stress();

        assert(rte_eal_cleanup() == 0);
        puts("Cross-chain IPC tests: PASS");
        return 0;
}
