/* SPDX-License-Identifier: BSD-3-Clause */
#include "onvm_combined_control.h"
#include "onvm_combined_dpdk.h"
#include "onvm_crosschain_ipc.h"

#include <rte_eal.h>
#include <rte_lcore.h>
#include <rte_malloc.h>
#include <rte_memzone.h>

#include <fcntl.h>
#include <inttypes.h>
#include <signal.h>
#include <limits.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>

#define COMBINED_ONVM_MAX_NFS AFXDP_MAX_CHAIN_LENGTH
_Static_assert(COMBINED_ONVM_MAX_NFS <= ONVM_MAX_CHAIN_LENGTH,
               "ONVM service-chain storage must cover every supervised stage");
#define COMBINED_NF_MSG_QUEUE_SIZE 128
#define ONVM_STAT_ADD(nf, field, value) \
        __atomic_fetch_add(&(nf)->stats.field, (uint64_t)(value), \
                           __ATOMIC_RELAXED)
#define ONVM_STAT_LOAD(nf, field) \
        __atomic_load_n(&(nf)->stats.field, __ATOMIC_RELAXED)

struct combined_onvm_child {
        pid_t pid;
        uint16_t service;
        uint16_t core;
        const char *path;
        /* Restarts so far (0 = the NF launched at startup). */
        uint32_t generation;
        /* Set by a restart until the replacement emits its first packet. */
        bool await_first_packet;
};

struct combined_onvm_control {
        struct afxdp_manager_ctx *ctx;
        /* Shared with the NF library: frame recovery after an NF dies. */
        struct onvm_nf_reclaim *reclaim;
        struct onvm_nf *nfs;
        struct port_info *ports;
        struct core_status *cores;
        struct onvm_configuration *config;
        struct rte_ring *incoming;
        struct rte_mempool *nf_cfg_pool;
        struct rte_mempool *msg_pool;
        uint16_t **services;
        uint16_t *service_counts;
        struct onvm_service_chain *default_chain;
        struct onvm_service_chain **default_chain_ptr;
        uint16_t next_instance;
        /* Set when stop_nf freed an instance's rings and swept every frame it
         * owned. Only such IDs are reused once the ID space is exhausted, so a
         * stale owner tag can never name a newly started NF. */
        bool retired_clean[MAX_NFS];
        /* One past the highest instance id ever started; the datapath scans
         * only [1, scan_limit) instead of all MAX_NFS slots. */
        uint16_t scan_limit;
        uint16_t running;
        uint16_t expected_nfs;
        struct combined_onvm_child children[COMBINED_ONVM_MAX_NFS];
        /* Datapath quiescence (see stop_nf): each port-1 thread that touches
         * NF rings advances its own epoch once per loop iteration. Padded so
         * the per-iteration store never shares a cache line. */
        struct {
                uint64_t epoch;
                uint32_t active;
                char pad[64 - sizeof(uint64_t) - sizeof(uint32_t)];
        } datapath[COMBINED_ONVM_DATAPATH_THREADS];
};

static int
reserve_zone(const char *name, size_t size, void **out) {
        const struct rte_memzone *mz = rte_memzone_reserve(
                name, size, rte_socket_id(), 0);
        if (!mz) {
                AFXDP_LOG_ERR("ONVM control: cannot reserve %s: %s",
                              name, rte_strerror(rte_errno));
                return -rte_errno;
        }
        memset(mz->addr, 0, size);
        *out = mz->addr;
        return 0;
}

static struct onvm_nf *
service_nf(struct combined_onvm_control *ctl, uint16_t service) {
        uint16_t id;
        if (service >= MAX_SERVICES || ctl->service_counts[service] == 0)
                return NULL;
        id = ctl->services[service][0];
        if (id >= MAX_NFS ||
            __atomic_load_n(&ctl->nfs[id].status, __ATOMIC_ACQUIRE) != NF_RUNNING)
                return NULL;
        return &ctl->nfs[id];
}

/* An NF that dies before it publishes itself is not visible to service_nf.
 * Each service has one supervised child, so at most one STARTING instance
 * can match. */
static struct onvm_nf *
starting_nf(struct combined_onvm_control *ctl, uint16_t service) {
        uint16_t limit = __atomic_load_n(&ctl->scan_limit, __ATOMIC_ACQUIRE);
        if (limit > MAX_NFS)
                limit = MAX_NFS;
        for (uint16_t id = 1; id < limit; id++) {
                struct onvm_nf *nf = &ctl->nfs[id];
                if (nf->service_id == service &&
                    __atomic_load_n(&nf->status, __ATOMIC_ACQUIRE) == NF_STARTING)
                        return nf;
        }
        return NULL;
}

/* IDs are handed out in increasing order. After the last ID has been used,
 * only IDs whose previous NF was fully reclaimed are reused. */
static uint16_t
allocate_instance(struct combined_onvm_control *ctl) {
        if (ctl->next_instance < MAX_NFS)
                return ctl->next_instance++;
        for (uint16_t id = 1; id < MAX_NFS; id++) {
                if (ctl->retired_clean[id] && !ctl->nfs[id].rx_q &&
                    (ctl->nfs[id].status == 0 || ctl->nfs[id].status == NF_STOPPED))
                        return id;
        }
        return MAX_NFS;
}

static const struct combined_onvm_child *
expected_child(const struct combined_onvm_control *ctl, uint16_t service) {
        for (unsigned i = 0; i < ctl->expected_nfs; i++)
                if (ctl->children[i].service == service)
                        return &ctl->children[i];
        return NULL;
}

/*
 * Supervision timeline. One JSON line on stdout per rare control-plane
 * transition of a supervised ONVM NF (exit detected, reclaim start/done,
 * restart spawned, NF starting/ready, first packet after a restart), each
 * stamped with CLOCK_REALTIME nanoseconds so it can be aligned with the time
 * a test signalled the NF and with the generator's receive series. Only the
 * manager control thread emits these, and only on those transitions; the
 * packet path is not touched.
 */
static uint64_t
supervision_clock_ns(void) {
        struct timespec now;
        clock_gettime(CLOCK_REALTIME, &now);
        return (uint64_t)now.tv_sec * 1000000000ULL + (uint64_t)now.tv_nsec;
}

static void __attribute__((format(printf, 4, 5)))
supervision_event(const char *event, uint64_t realtime_ns, uint16_t service,
                  const char *fields, ...) {
        va_list args;

        flockfile(stdout);
        printf("{\"onvm_supervision\":true,\"event\":\"%s\","
               "\"realtime_ns\":%" PRIu64 ",\"service\":%u",
               event, realtime_ns, (unsigned)service);
        va_start(args, fields);
        vprintf(fields, args);
        va_end(args);
        printf("}\n");
        fflush(stdout);
        funlockfile(stdout);
}

static void
report_nf_lifecycle(const struct combined_onvm_control *ctl, const char *event,
                    uint16_t service, uint16_t instance) {
        const struct combined_onvm_child *child = expected_child(ctl, service);

        supervision_event(event, supervision_clock_ns(), service,
                          ",\"instance\":%u,\"pid\":%ld,\"generation\":%u",
                          (unsigned)instance, child ? (long)child->pid : 0L,
                          child ? child->generation : 0u);
}

/* Returns the number of packets (frames) freed back to their pool. */
static unsigned
drain_packet_ring(struct rte_ring *ring) {
        struct rte_mbuf *m;
        unsigned drained = 0;
        if (!ring)
                return 0;
        while (rte_ring_dequeue(ring, (void **)&m) == 0) {
                onvm_get_pkt_meta(m)->owner = 0;
                rte_pktmbuf_free(m);
                drained++;
        }
        return drained;
}

static void
remove_service_instance(struct combined_onvm_control *ctl,
                        uint16_t service, uint16_t instance) {
        uint16_t count;
        if (service >= MAX_SERVICES)
                return;
        count = ctl->service_counts[service];
        for (uint16_t i = 0; i < count; i++) {
                if (ctl->services[service][i] != instance)
                        continue;
                for (; i + 1 < count; i++)
                        ctl->services[service][i] = ctl->services[service][i + 1];
                ctl->services[service][count - 1] = 0;
                ctl->service_counts[service]--;
                return;
        }
}

/*
 * Wait until every active port-1 datapath thread has finished the loop
 * iteration it was in when the caller unpublished an NF. Two epoch advances
 * are required: the iteration in flight at the snapshot may have read the
 * old status before the unpublish became visible to it, and the following
 * iteration may also have been started before; the one after that cannot.
 * Returns false if a thread did not advance in time (then nothing may be
 * freed: leaking one NF's rings is safe, freeing them under a reader is not).
 */
static bool
wait_datapath_quiescent(struct combined_onvm_control *ctl) {
        uint64_t snapshot[COMBINED_ONVM_DATAPATH_THREADS];

        __atomic_thread_fence(__ATOMIC_SEQ_CST);
        for (unsigned t = 0; t < COMBINED_ONVM_DATAPATH_THREADS; t++)
                snapshot[t] = __atomic_load_n(&ctl->datapath[t].epoch,
                                              __ATOMIC_ACQUIRE);
        for (unsigned t = 0; t < COMBINED_ONVM_DATAPATH_THREADS; t++) {
                for (unsigned spins = 0; ; spins++) {
                        if (!__atomic_load_n(&ctl->datapath[t].active,
                                             __ATOMIC_ACQUIRE) ||
                            __atomic_load_n(&ctl->datapath[t].epoch,
                                            __ATOMIC_ACQUIRE) >= snapshot[t] + 2)
                                break;
                        if (spins >= 20000) {            /* about 1 s */
                                AFXDP_LOG_ERR("ONVM datapath thread %u did not quiesce; "
                                              "retaining the stopped NF's rings", t);
                                return false;
                        }
                        usleep(50);
                }
        }
        return true;
}

/*
 * Frame recovery after an NF dies (zero copy; see struct onvm_nf_reclaim).
 *
 * park_other_nfs() asks every other running NF to stop at the top of its loop
 * and waits until each has acknowledged. A parked NF holds no packet it has
 * not tagged and consumes nothing, so a frame still tagged with the dead NF
 * is then either on a ring (it was handed on and not yet consumed) or was
 * held privately by the dead NF. Returns false if an NF did not park within
 * about 200 ms (for example because it died too): then nothing tagged is
 * freed, since freeing a frame another NF may still hold would be far worse
 * than leaking it. pause_gen is left odd either way; resume_nfs() releases.
 */
static bool
park_other_nfs(struct combined_onvm_control *ctl, uint16_t except,
               uint32_t *gen_out) {
        struct onvm_nf_reclaim *rc = ctl->reclaim;
        uint16_t limit = __atomic_load_n(&ctl->scan_limit, __ATOMIC_ACQUIRE);
        uint32_t gen = __atomic_load_n(&rc->pause_gen, __ATOMIC_RELAXED) + 1;

        __atomic_store_n(&rc->pause_gen, gen, __ATOMIC_SEQ_CST);
        *gen_out = gen;
        if (limit > MAX_NFS)
                limit = MAX_NFS;
        for (uint16_t id = 1; id < limit; id++) {
                const struct onvm_nf_reclaim_slot *slot = &rc->slot[id];

                if (id == except ||
                    __atomic_load_n(&ctl->nfs[id].status, __ATOMIC_ACQUIRE) != NF_RUNNING)
                        continue;
                if (!__atomic_load_n(&slot->armed, __ATOMIC_ACQUIRE))
                        return false;   /* an NF without frame recovery */
                for (unsigned spins = 0;
                     __atomic_load_n(&slot->park_ack, __ATOMIC_ACQUIRE) != gen;
                     spins++) {
                        if (spins >= 4000)
                                return false;
                        usleep(50);
                }
        }
        return true;
}

static void
resume_nfs(struct combined_onvm_control *ctl, uint32_t gen) {
        __atomic_store_n(&ctl->reclaim->pause_gen, gen + 1, __ATOMIC_SEQ_CST);
}

/*
 * Free the burst the dead NF had dequeued but not yet tagged: rx ring
 * consumer tail - rx_snap packets at the start of its slot's pkts[]. None of
 * them was handed on (handing on starts after the tagging). Also return any
 * dequeue the NF claimed but did not complete to the ring, which only that
 * NF consumed, so the drain that follows frees those packets.
 */
static unsigned
reclaim_untagged_burst(struct onvm_nf *nf, struct onvm_nf_reclaim_slot *slot) {
        struct rte_ring *r = nf->rx_q;
        uint32_t pending;
        unsigned freed = 0;

        if (!r)
                return 0;
        if (r->cons.head != r->cons.tail)
                r->cons.head = r->cons.tail;
        pending = r->cons.tail - __atomic_load_n(&slot->rx_snap, __ATOMIC_ACQUIRE);
        if (pending > PACKET_READ_SIZE) {
                AFXDP_LOG_ERR("ONVM NF %u: inconsistent frame-recovery record "
                              "(%u untagged); not freeing it",
                              (unsigned)nf->instance_id, pending);
                return 0;
        }
        for (uint32_t i = 0; i < pending; i++) {
                struct rte_mbuf *m = slot->pkts[i];

                if (!m)
                        continue;
                onvm_get_pkt_meta(m)->owner = 0;
                rte_pktmbuf_free(m);
                freed++;
        }
        return freed;
}

/* Mark every UMEM frame whose mbuf is on ring r (consumer tail to producer
 * tail). The ring's only consumer is parked, so that range cannot shrink. */
static void
mark_ring_frames(const struct rte_ring *r, uintptr_t umem, uint64_t *queued) {
        const void *const *slots;
        uint32_t tail, head;

        if (!r)
                return;
        slots = (const void *const *)&r[1];
        tail = __atomic_load_n(&r->cons.tail, __ATOMIC_ACQUIRE);
        head = __atomic_load_n(&r->prod.tail, __ATOMIC_ACQUIRE);
        for (uint32_t i = tail; i != head; i++) {
                const struct rte_mbuf *m = slots[i & r->mask];
                uintptr_t buf = m ? (uintptr_t)m->buf_addr : 0;
                uint64_t frame;

                if (buf < umem || buf - umem >= AFXDP_UMEM_TOTAL_BYTES)
                        continue;
                frame = (buf - umem) / AFXDP_FRAME_SIZE;
                queued[frame / 64] |= 1ULL << (frame % 64);
        }
}

/*
 * Free every frame still tagged with the dead NF that is not on any NF ring:
 * the dead NF held it privately (its burst in progress, its staging buffers).
 * Every consumer rewrites the tag, and the NF library clears it when it frees
 * a packet, so a tagged frame off the rings belongs to no one else.
 * Requires park_other_nfs() to have succeeded. Returns the frames freed.
 */
static unsigned
sweep_owned_frames(struct combined_onvm_control *ctl, uint16_t owner,
                   unsigned *refused) {
        struct afxdp_manager_ctx *ctx = ctl->ctx;
        struct afxdp_socket_info *sock[2] = { ctx->xsk_socket,
                                              ctx->xsk_socket_dpdk };
        uint16_t limit = __atomic_load_n(&ctl->scan_limit, __ATOMIC_ACQUIRE);
        uint64_t *queued;
        uintptr_t umem;
        unsigned freed = 0;

        *refused = 0;
        if (!sock[1] || !sock[1]->umem)
                return 0;
        umem = (uintptr_t)sock[1]->umem->buffer;
        queued = calloc(AFXDP_UMEM_TOTAL_BYTES / AFXDP_FRAME_SIZE / 64 + 1,
                        sizeof(*queued));
        if (!queued) {
                AFXDP_LOG_ERR("ONVM NF %u: no memory for the frame sweep",
                              (unsigned)owner);
                return 0;
        }
        if (limit > MAX_NFS)
                limit = MAX_NFS;
        for (uint16_t id = 1; id < limit; id++) {
                mark_ring_frames(ctl->nfs[id].rx_q, umem, queued);
                mark_ring_frames(ctl->nfs[id].tx_q, umem, queued);
        }
        for (unsigned s = 0; s < 2; s++) {
                uint64_t first;

                if (!sock[s] || !sock[s]->frame_mbuf)
                        continue;
                first = sock[s]->slice_byte_start / AFXDP_FRAME_SIZE;
                for (uint32_t i = 0; i < sock[s]->slice_frame_count; i++) {
                        struct rte_mbuf *m = sock[s]->frame_mbuf[i];
                        uint64_t frame = first + i;

                        if (!m || onvm_get_pkt_meta(m)->owner != owner ||
                            (queued[frame / 64] & (1ULL << (frame % 64))))
                                continue;
#ifdef AFXDP_VALIDATION
                        if (sock[s]->frame_validation[i].state !=
                            AFXDP_FRAME_DPDK_OWNED) {
                                (*refused)++;
                                AFXDP_LOG_ERR("frame sweep: frame %u of %s tagged "
                                              "with NF %u is in state %u, not "
                                              "DPDK_OWNED; left alone", i,
                                              sock[s]->role_name, (unsigned)owner,
                                              sock[s]->frame_validation[i].state);
                                continue;
                        }
#endif
                        onvm_get_pkt_meta(m)->owner = 0;
                        rte_pktmbuf_free(m);
                        freed++;
                }
        }
        free(queued);
        return freed;
}

/* cause: "exit_detected", "nf_stopping" or "shutdown" (supervision events). */
static void
stop_nf(struct combined_onvm_control *ctl, struct onvm_nf *nf,
        const char *cause) {
        uint8_t status;
        uint16_t service, instance;
        unsigned rx_frames, tx_frames;
        unsigned untagged_frames = 0, swept_frames = 0, refused_frames = 0;
        struct onvm_nf_reclaim_slot *slot = NULL;
        bool shutdown = strcmp(cause, "shutdown") == 0;
        bool armed = false;
        uint32_t gen = 0;

        if (!nf)
                return;
        status = __atomic_load_n(&nf->status, __ATOMIC_ACQUIRE);
        if (status != NF_RUNNING && status != NF_STARTING &&
            !(shutdown && status == NF_STOPPED && nf->rx_q))
                return;
        service = nf->service_id;
        instance = nf->instance_id;
        supervision_event("reclaim_start", supervision_clock_ns(), service,
                          ",\"instance\":%u,\"cause\":\"%s\"",
                          (unsigned)instance, cause);
        remove_service_instance(ctl, nf->service_id, nf->instance_id);
        if (status == NF_RUNNING && ctl->running > 0)
                ctl->running--;
        /* Unpublish first: service lookups and egress dequeue skip non-RUNNING
         * NFs. Only free the rings once no datapath iteration can still hold
         * them (a supervised NF can die while the port-1 threads run). */
        __atomic_store_n(&nf->status, NF_STOPPED, __ATOMIC_SEQ_CST);
        bool quiescent = shutdown || wait_datapath_quiescent(ctl);
        bool parked = shutdown || (quiescent && ctl->reclaim &&
                                   park_other_nfs(ctl, instance, &gen));
        if (!parked) {
                /* A producer can still be using the unpublished ring. Keep its
                 * storage and instance ID until shutdown has joined the workers
                 * and reaped the child processes. */
                if (gen)
                        resume_nfs(ctl, gen);
                supervision_event("reclaim_done", supervision_clock_ns(), service,
                                  ",\"instance\":%u,\"cause\":\"%s\","
                                  "\"quiescent\":%s,\"parked\":false,"
                                  "\"frames_reclaimed\":0,\"rings_retained\":true",
                                  (unsigned)instance, cause, quiescent ? "true" : "false");
                return;
        }
        if (ctl->reclaim && instance > 0 && instance < MAX_NFS) {
                slot = &ctl->reclaim->slot[instance];
                armed = __atomic_load_n(&slot->armed, __ATOMIC_ACQUIRE) != 0;
        }
        if (armed)
                untagged_frames = reclaim_untagged_burst(nf, slot);
        rx_frames = drain_packet_ring(nf->rx_q);
        tx_frames = drain_packet_ring(nf->tx_q);
        if (armed)
                swept_frames = sweep_owned_frames(ctl, instance, &refused_frames);
        if (slot)
                memset(slot, 0, sizeof(*slot));
        if (nf->rx_q) rte_ring_free(nf->rx_q);
        if (nf->tx_q) rte_ring_free(nf->tx_q);
        if (nf->msg_q) rte_ring_free(nf->msg_q);
        if (nf->tag) rte_free(nf->tag);
        memset(nf, 0, sizeof(*nf));
        __atomic_store_n(&nf->status, NF_STOPPED, __ATOMIC_RELEASE);
        if (instance > 0 && instance < MAX_NFS)
                ctl->retired_clean[instance] = refused_frames == 0;
        if (gen)
                resume_nfs(ctl, gen);
        /* frames_reclaimed includes both ring and privately held packets. */
        supervision_event("reclaim_done", supervision_clock_ns(), service,
                          ",\"instance\":%u,\"cause\":\"%s\","
                          "\"quiescent\":true,\"frames_reclaimed\":%u,"
                          "\"rx_ring_frames\":%u,\"tx_ring_frames\":%u,"
                          "\"recovery_armed\":%s,\"parked\":%s,"
                          "\"untagged_frames\":%u,\"swept_frames\":%u,"
                          "\"sweep_refused\":%u",
                          (unsigned)instance, cause,
                          rx_frames + tx_frames + untagged_frames + swept_frames,
                          rx_frames, tx_frames, armed ? "true" : "false",
                          parked ? "true" : "false", untagged_frames,
                          swept_frames, refused_frames);
}

static int
start_nf(struct combined_onvm_control *ctl, struct onvm_nf_init_cfg *cfg) {
        struct onvm_nf *nf;
        const struct combined_onvm_child *child;
        uint16_t id;
        char name[64];

        if (!cfg || cfg->status != NF_WAITING_FOR_ID)
                return -EINVAL;
        if (cfg->service_id == 0 || cfg->service_id >= MAX_SERVICES) {
                cfg->status = NF_SERVICE_MAX;
                return -EINVAL;
        }
        child = expected_child(ctl, cfg->service_id);
        if (!child || cfg->core != child->core) {
                cfg->status = NF_CORE_OUT_OF_RANGE;
                return -EINVAL;
        }
        id = cfg->instance_id == (uint16_t)NF_NO_ID
                ? allocate_instance(ctl) : cfg->instance_id;
        if (id == 0 || id >= MAX_NFS ||
            (ctl->nfs[id].status != 0 && ctl->nfs[id].status != NF_STOPPED) ||
            ctl->nfs[id].rx_q) {
                cfg->status = id >= MAX_NFS ? NF_NO_IDS : NF_ID_CONFLICT;
                return -ENOSPC;
        }

        nf = &ctl->nfs[id];
        ctl->retired_clean[id] = false;
        memset(nf, 0, sizeof(*nf));
        memset(&ctl->reclaim->slot[id], 0, sizeof(ctl->reclaim->slot[id]));
        nf->instance_id = id;
        nf->service_id = cfg->service_id;
        nf->thread_info.core = cfg->core;
        nf->flags.init_options = cfg->init_options;
        nf->flags.time_to_live = cfg->time_to_live;
        nf->flags.pkt_limit = cfg->pkt_limit;
        nf->tag = cfg->tag;

        snprintf(name, sizeof(name), MP_NF_RXQ_NAME, id);
        nf->rx_q = rte_ring_create(name, COMBINED_NF_QUEUE_RINGSIZE, rte_socket_id(),
                                   RING_F_SC_DEQ);
        snprintf(name, sizeof(name), MP_NF_TXQ_NAME, id);
        nf->tx_q = rte_ring_create(name, COMBINED_NF_QUEUE_RINGSIZE, rte_socket_id(),
                                   RING_F_SC_DEQ);
        snprintf(name, sizeof(name), _NF_MSG_QUEUE_NAME, id);
        nf->msg_q = rte_ring_create(name, COMBINED_NF_MSG_QUEUE_SIZE,
                                    rte_socket_id(), RING_F_SC_DEQ);
        if (!nf->rx_q || !nf->tx_q || !nf->msg_q) {
                if (nf->rx_q) rte_ring_free(nf->rx_q);
                if (nf->tx_q) rte_ring_free(nf->tx_q);
                if (nf->msg_q) rte_ring_free(nf->msg_q);
                memset(nf, 0, sizeof(*nf));
                cfg->status = NF_NO_IDS;
                return -ENOMEM;
        }
        if (id >= __atomic_load_n(&ctl->scan_limit, __ATOMIC_RELAXED))
                __atomic_store_n(&ctl->scan_limit, (uint16_t)(id + 1),
                                 __ATOMIC_RELEASE);
        nf->status = NF_STARTING;
        cfg->instance_id = id;
        cfg->status = NF_STARTING;
        AFXDP_LOG_INFO("ONVM NF STARTING: instance=%u service=%u core=%u",
                       id, cfg->service_id, cfg->core);
        return 0;
}

static void
process_messages(struct combined_onvm_control *ctl) {
        struct onvm_nf_msg *msg;
        while (rte_ring_dequeue(ctl->incoming, (void **)&msg) == 0) {
                switch (msg->msg_type) {
                case MSG_NF_STARTING: {
                        struct onvm_nf_init_cfg *cfg = msg->msg_data;
                        if (start_nf(ctl, cfg) == 0)
                                report_nf_lifecycle(ctl, "nf_starting",
                                                    cfg->service_id,
                                                    cfg->instance_id);
                        break;
                }
                case MSG_NF_READY: {
                        struct onvm_nf *nf = msg->msg_data;
                        if (nf && nf->status == NF_STARTING &&
                            ctl->service_counts[nf->service_id] < MAX_NFS_PER_SERVICE) {
                                uint16_t pos = ctl->service_counts[nf->service_id]++;
                                ctl->services[nf->service_id][pos] = nf->instance_id;
                                nf->status = NF_RUNNING;
                                ctl->running++;
                                AFXDP_LOG_INFO("ONVM NF READY: instance=%u service=%u",
                                               nf->instance_id, nf->service_id);
                                report_nf_lifecycle(ctl, "nf_ready",
                                                    nf->service_id,
                                                    nf->instance_id);
                        }
                        break;
                }
                case MSG_NF_STOPPING:
                        stop_nf(ctl, msg->msg_data, "nf_stopping");
                        break;
                default:
                        AFXDP_LOG_WARN("unsupported ONVM control message %u",
                                       msg->msg_type);
                        break;
                }
                rte_mempool_put(ctl->msg_pool, msg);
        }
}

/* BEGIN onvm_child_binary (compiled in isolation by tests/test_e5_real_nfs.py) */
/*
 * Opt-in executable per ONVM service id (experiment E5). An unset or empty
 * AFXDP_ONVM_NF_BINARIES keeps the stock forwarder given as fallback. The
 * form is "id=/absolute/path[,id=/absolute/path...]" with ids 1..nfs; a
 * service the list omits keeps the fallback. NF arguments stay with the
 * fixed argv of launch_child(); an override may name a launcher such as
 * examples/upstream/onvm_nf_exec.sh, which appends AFXDP_ONVM_NF_ARGS_<id>.
 * Returns NULL, after logging, for a malformed list, an id outside 1..nfs,
 * a repeated id, or a relative or oversized path.
 */
static const char *
onvm_child_binary(uint16_t service, uint16_t nfs, const char *fallback) {
        static char chosen[COMBINED_ONVM_MAX_NFS + 1][PATH_MAX];
        const char *spec = getenv("AFXDP_ONVM_NF_BINARIES");
        const char *path = NULL;
        size_t path_len = 0;
        uint32_t seen = 0;

        if (!spec || !*spec)
                return fallback;
        if (service < 1 || service > nfs || nfs > COMBINED_ONVM_MAX_NFS)
                goto invalid;
        for (const char *item = spec;;) {
                const char *value;
                const char *stop;
                char *end;
                unsigned long id;

                if (*item < '0' || *item > '9')
                        goto invalid;
                errno = 0;
                id = strtoul(item, &end, 10);
                if (errno || *end != '=' || id < 1 || id > nfs ||
                    (seen & (UINT32_C(1) << id)))
                        goto invalid;
                seen |= UINT32_C(1) << id;
                value = end + 1;
                stop = strchr(value, ',');
                if (!stop)
                        stop = value + strlen(value);
                if (*value != '/' || (size_t)(stop - value) >= PATH_MAX)
                        goto invalid;
                if (id == service) {
                        path = value;
                        path_len = (size_t)(stop - value);
                }
                if (!*stop)
                        break;
                item = stop + 1;
        }
        if (!path)
                return fallback;
        snprintf(chosen[service], sizeof(chosen[service]), "%.*s",
                 (int)path_len, path);
        AFXDP_LOG_INFO("ONVM service %u NF binary override: %s", service,
                       chosen[service]);
        return chosen[service];
invalid:
        AFXDP_LOG_ERR("invalid AFXDP_ONVM_NF_BINARIES=\"%s\" for service %u: "
                      "expected id=/absolute/path[,...] with distinct ids 1..%u",
                      spec, service, nfs);
        return NULL;
}
/* END onvm_child_binary */

int
combined_onvm_control_init(struct afxdp_manager_ctx *ctx) {
        struct combined_onvm_control *ctl = calloc(1, sizeof(*ctl));
        int ret;
        if (!ctl)
                return -ENOMEM;
        ctl->next_instance = 1;
        ctl->ctx = ctx;
        ctl->expected_nfs = ctx->cfg.onvm_chain_length;
        if (ctl->expected_nfs < 1 || ctl->expected_nfs > COMBINED_ONVM_MAX_NFS) {
                free(ctl);
                return -EINVAL;
        }
        ctx->onvm_control = ctl;

        ret = reserve_zone(MZ_NF_INFO, sizeof(*ctl->nfs) * MAX_NFS,
                           (void **)&ctl->nfs);
        if (ret) return ret;
        ret = reserve_zone(MZ_NF_RECLAIM, sizeof(*ctl->reclaim),
                           (void **)&ctl->reclaim);
        if (ret) return ret;
        ret = reserve_zone(MZ_PORT_INFO, sizeof(*ctl->ports),
                           (void **)&ctl->ports);
        if (ret) return ret;
        ret = reserve_zone(MZ_CORES_STATUS, sizeof(*ctl->cores) * RTE_MAX_LCORE,
                           (void **)&ctl->cores);
        if (ret) return ret;
        ret = reserve_zone(MZ_SERVICES_INFO,
                           sizeof(*ctl->services) * MAX_SERVICES,
                           (void **)&ctl->services);
        if (ret) return ret;
        ret = reserve_zone(MZ_NF_PER_SERVICE_INFO,
                           sizeof(*ctl->service_counts) * MAX_SERVICES,
                           (void **)&ctl->service_counts);
        if (ret) return ret;
        ret = reserve_zone(MZ_ONVM_CONFIG, sizeof(*ctl->config),
                           (void **)&ctl->config);
        if (ret) return ret;
        ret = reserve_zone(MZ_SCP_INFO, sizeof(*ctl->default_chain_ptr),
                           (void **)&ctl->default_chain_ptr);
        if (ret) return ret;

        for (uint16_t i = 0; i < MAX_SERVICES; i++) {
                ctl->services[i] = rte_calloc("combined_service",
                                               MAX_NFS_PER_SERVICE,
                                               sizeof(uint16_t), 0);
                if (!ctl->services[i])
                        return -ENOMEM;
        }
        ctl->ports->num_ports = 2;
        ctl->ports->id[0] = 0;
        ctl->ports->id[1] = 1;
        for (unsigned i = 0; i < RTE_MAX_LCORE; i++)
                ctl->cores[i].enabled = rte_lcore_is_enabled(i);

        ctl->default_chain = rte_zmalloc("combined_default_chain",
                                         sizeof(*ctl->default_chain), 0);
        if (!ctl->default_chain)
                return -ENOMEM;
        ctl->default_chain->chain_length = ctl->expected_nfs;
        for (uint16_t i = 1; i <= ctl->expected_nfs; i++) {
                ctl->default_chain->sc[i].action = ONVM_NF_ACTION_TONF;
                ctl->default_chain->sc[i].destination = i;
        }
        *ctl->default_chain_ptr = ctl->default_chain;

        ctl->nf_cfg_pool = rte_mempool_create(
                _NF_MEMPOOL_NAME, MAX_NFS, sizeof(struct onvm_nf_init_cfg),
                0, 0, NULL, NULL, NULL, NULL, rte_socket_id(), 0);
        ctl->msg_pool = rte_mempool_create(
                _NF_MSG_POOL_NAME, MAX_NFS * COMBINED_NF_MSG_QUEUE_SIZE,
                sizeof(struct onvm_nf_msg), 8, 0, NULL, NULL, NULL, NULL,
                rte_socket_id(), 0);
        ctl->incoming = rte_ring_create(_MGR_MSG_QUEUE_NAME, MAX_NFS,
                                        rte_socket_id(), RING_F_SC_DEQ);
        if (!ctl->nf_cfg_pool || !ctl->msg_pool || !ctl->incoming)
                return -ENOMEM;

        for (uint16_t i = 0; i < ctl->expected_nfs; i++) {
                bool last = i + 1 == ctl->expected_nfs;
                const char *path = onvm_child_binary(
                        (uint16_t)(i + 1), ctl->expected_nfs,
                        last ? AFXDP_REPO_ROOT "/examples/bridge/build/bridge"
                             : AFXDP_REPO_ROOT "/examples/simple_forward/build/simple_forward");
                if (!path)
                        return -EINVAL;
                ctl->children[i] = (struct combined_onvm_child) {
                        .service = (uint16_t)(i + 1),
                        .core = (uint16_t)ctx->onvm_nf_cores[i],
                        .path = path,
                };
        }
        AFXDP_LOG_INFO("ONVM control plane ready: %u-NF standard shared ABI chain",
                       ctl->expected_nfs);
        return 0;
}

static int
redirect_child_logs(const struct combined_onvm_child *child) {
        const char *dir = getenv("AFXDP_CHILD_LOG_DIR");
        char stdout_path[PATH_MAX];
        char stderr_path[PATH_MAX];
        int stdout_fd;
        int stderr_fd;

        if (!dir || !*dir)
                return 0;
        if (snprintf(stdout_path, sizeof(stdout_path),
                     "%s/onvm-parent-%ld-service-%u-pid-%ld.stdout", dir,
                     (long)getppid(), child->service, (long)getpid()) >=
            (int)sizeof(stdout_path) ||
            snprintf(stderr_path, sizeof(stderr_path),
                     "%s/onvm-parent-%ld-service-%u-pid-%ld.stderr", dir,
                     (long)getppid(), child->service, (long)getpid()) >=
            (int)sizeof(stderr_path))
                return -ENAMETOOLONG;

        stdout_fd = open(stdout_path, O_WRONLY | O_CREAT | O_APPEND, 0644);
        if (stdout_fd < 0)
                return -errno;
        stderr_fd = open(stderr_path, O_WRONLY | O_CREAT | O_APPEND, 0644);
        if (stderr_fd < 0) {
                int saved_errno = errno;
                close(stdout_fd);
                return -saved_errno;
        }
        /* Existing NFs write their CSV summaries in the current directory.
         * Keep those artifacts with the rest of this run's evidence. */
        if (chdir(dir) < 0) {
                int saved_errno = errno;
                close(stdout_fd);
                close(stderr_fd);
                return -saved_errno;
        }
        if (dup2(stdout_fd, STDOUT_FILENO) < 0 ||
            dup2(stderr_fd, STDERR_FILENO) < 0) {
                int saved_errno = errno;
                close(stdout_fd);
                close(stderr_fd);
                return -saved_errno;
        }
        close(stdout_fd);
        close(stderr_fd);
        return 0;
}

static int
launch_child(struct combined_onvm_child *child, bool last) {
        char core[16], service[16], destination[16];
        char huge_arg[PATH_MAX + 16];
        char prefix_arg[128];
        const char *huge_dir = getenv("AFXDP_HUGE_DIR");
        const char *file_prefix = getenv("AFXDP_FILE_PREFIX");
        char *child_argv[24];
        int arg = 0;
        pid_t pid;
        snprintf(core, sizeof(core), "%u", child->core);
        snprintf(service, sizeof(service), "%u", child->service);
        snprintf(destination, sizeof(destination), "%u", child->service + 1);
        if (access(child->path, X_OK) != 0) {
                AFXDP_LOG_ERR("required ONVM NF is not executable: %s", child->path);
                return -ENOENT;
        }
        pid = fork();
        if (pid < 0)
                return -errno;
        if (pid == 0) {
                int redirect_ret = redirect_child_logs(child);
                if (redirect_ret < 0) {
                        dprintf(STDERR_FILENO,
                                "cannot create ONVM child logs: %s\n",
                                strerror(-redirect_ret));
                        _exit(126);
                }
                child_argv[arg++] = (char *)child->path;
                child_argv[arg++] = "-l";
                child_argv[arg++] = core;
                child_argv[arg++] = "-n";
                child_argv[arg++] = "4";
                child_argv[arg++] = "--proc-type=secondary";
                if (huge_dir && *huge_dir) {
                        snprintf(huge_arg, sizeof(huge_arg), "--huge-dir=%s",
                                 huge_dir);
                        child_argv[arg++] = huge_arg;
                }
                if (file_prefix && *file_prefix) {
                        snprintf(prefix_arg, sizeof(prefix_arg),
                                 "--file-prefix=%s", file_prefix);
                        child_argv[arg++] = prefix_arg;
                }
                child_argv[arg++] = "--";
                child_argv[arg++] = "-r";
                child_argv[arg++] = service;
                child_argv[arg++] = "--";
                if (!last) {
                        child_argv[arg++] = "-d";
                        child_argv[arg++] = destination;
                }
                /* The stock example NFs otherwise clear the terminal and
                 * dump one packet every million packets. Manager statistics
                 * are the authoritative combined-run output. */
                child_argv[arg++] = "-p";
                child_argv[arg++] = "4294967295";
                child_argv[arg] = NULL;
                execv(child->path, child_argv);
                _exit(127);
        }
        child->pid = pid;
        return 0;
}

int
combined_onvm_launch_and_wait(struct afxdp_manager_ctx *ctx) {
        struct combined_onvm_control *ctl = ctx->onvm_control;
        uint64_t waited_ms = 0;
        int ret;
        if (ctx->cfg.onvm_diagnostic_wait)
                return 0;
#ifdef AFXDP_VALIDATION
        {
                const char *delay_text = getenv("AFXDP_TEST_ONVM_STARTUP_DELAY_MS");
                unsigned long delay_ms = delay_text
                        ? strtoul(delay_text, NULL, 10) : 0;
                if (delay_ms > 60000)
                        delay_ms = 60000;
                if (delay_ms > 0)
                        AFXDP_LOG_WARN("validation fault: delaying ONVM startup by %lu ms",
                                       delay_ms);
                while (delay_ms > 0 && !ctx->global_exit) {
                        unsigned long step = delay_ms > 10 ? 10 : delay_ms;
                        usleep(step * 1000);
                        delay_ms -= step;
                }
                if (ctx->global_exit) {
                        AFXDP_LOG_ERR("ONVM startup interrupted before NF launch");
                        return -EINTR;
                }
        }
#endif
        for (unsigned i = 0; i < ctl->expected_nfs; i++) {
                ret = launch_child(&ctl->children[i], i + 1 == ctl->expected_nfs);
                if (ret)
                        return ret;
        }
        while (waited_ms < (uint64_t)ctx->cfg.onvm_readiness_timeout * 1000) {
                process_messages(ctl);
                bool ready = true;
                for (uint16_t service = 1; service <= ctl->expected_nfs; service++)
                        if (!service_nf(ctl, service)) {
                                ready = false;
                                break;
                        }
                if (ready)
                        return 0;
                usleep(10000);
                waited_ms += 10;
        }
        AFXDP_LOG_ERR("ONVM readiness timeout after %u seconds",
                      ctx->cfg.onvm_readiness_timeout);
        return -ETIMEDOUT;
}

static void
report_nf_exit(const struct combined_onvm_child *child,
               const struct onvm_nf *nf, int status, uint64_t realtime_ns) {
        char exit_code[16] = "null", signal_number[16] = "null";

        if (WIFEXITED(status))
                snprintf(exit_code, sizeof(exit_code), "%d", WEXITSTATUS(status));
        if (WIFSIGNALED(status))
                snprintf(signal_number, sizeof(signal_number), "%d",
                         WTERMSIG(status));
        supervision_event("nf_exit_detected", realtime_ns, child->service,
                          ",\"instance\":%u,\"pid\":%ld,\"generation\":%u,"
                          "\"exit_code\":%s,\"signal\":%s",
                          nf ? (unsigned)nf->instance_id : 0u, (long)child->pid,
                          child->generation, exit_code, signal_number);
}

/* Polled from the control step (every ~10 ms) while a restarted NF has not
 * yet transmitted: the NF's own TX counter lives in the shared NF table. */
static void
watch_first_packet(struct combined_onvm_control *ctl,
                   struct combined_onvm_child *child) {
        struct onvm_nf *nf = service_nf(ctl, child->service);
        uint64_t tx;

        if (!nf)
                return;
        tx = ONVM_STAT_LOAD(nf, tx);
        if (tx == 0)
                return;
        child->await_first_packet = false;
        supervision_event("first_packet_after_restart", supervision_clock_ns(),
                          child->service,
                          ",\"instance\":%u,\"pid\":%ld,\"generation\":%u,"
                          "\"nf_tx\":%" PRIu64 ",\"nf_rx\":%" PRIu64,
                          (unsigned)nf->instance_id, (long)child->pid,
                          child->generation, tx,
                          (uint64_t)ONVM_STAT_LOAD(nf, rx));
}

void
combined_onvm_control_step(struct afxdp_manager_ctx *ctx) {
        struct combined_onvm_control *ctl = ctx->onvm_control;
        if (!ctl)
                return;
        process_messages(ctl);
        for (unsigned i = 0; i < ctl->expected_nfs; i++) {
                struct combined_onvm_child *child = &ctl->children[i];
                struct onvm_nf *nf;
                pid_t previous_pid;
                int status;
                if (child->pid <= 0)
                        continue;
                if (waitpid(child->pid, &status, WNOHANG) <= 0) {
                        if (child->await_first_packet)
                                watch_first_packet(ctl, child);
                        continue;
                }
                nf = service_nf(ctl, child->service);
                if (!nf)
                        nf = starting_nf(ctl, child->service);
                report_nf_exit(child, nf, status, supervision_clock_ns());
                AFXDP_LOG_WARN("supervised ONVM NF service %u exited; restarting",
                               child->service);
                stop_nf(ctl, nf, "exit_detected");
                previous_pid = child->pid;
                child->pid = 0;
                child->await_first_packet = false;
                if (!ctx->global_exit &&
                    launch_child(child, i + 1 == ctl->expected_nfs) != 0) {
                        AFXDP_LOG_ERR("failed to restart ONVM NF service %u",
                                      child->service);
                        ctx->global_exit = true;
                } else if (child->pid > 0) {
                        child->generation++;
                        child->await_first_packet = true;
                        supervision_event("restart_spawned",
                                          supervision_clock_ns(), child->service,
                                          ",\"pid\":%ld,\"previous_pid\":%ld,"
                                          "\"generation\":%u",
                                          (long)child->pid, (long)previous_pid,
                                          child->generation);
                }
        }
}

bool
combined_onvm_service_ready(struct afxdp_manager_ctx *ctx,
                            uint16_t service_id) {
        return ctx && ctx->onvm_control &&
               service_nf(ctx->onvm_control, service_id) != NULL;
}

void
combined_onvm_datapath_online(struct afxdp_manager_ctx *ctx, unsigned thread) {
        if (ctx->onvm_control && thread < COMBINED_ONVM_DATAPATH_THREADS)
                __atomic_store_n(&ctx->onvm_control->datapath[thread].active, 1,
                                 __ATOMIC_RELEASE);
}

uint64_t *
combined_onvm_datapath_epoch(struct afxdp_manager_ctx *ctx, unsigned thread) {
        return ctx->onvm_control && thread < COMBINED_ONVM_DATAPATH_THREADS
                ? &ctx->onvm_control->datapath[thread].epoch : NULL;
}

void
combined_onvm_datapath_offline(struct afxdp_manager_ctx *ctx, unsigned thread) {
        if (ctx->onvm_control && thread < COMBINED_ONVM_DATAPATH_THREADS)
                __atomic_store_n(&ctx->onvm_control->datapath[thread].active, 0,
                                 __ATOMIC_RELEASE);
}

unsigned
combined_onvm_service_capacity(struct afxdp_manager_ctx *ctx,
                               uint16_t service_id) {
        struct onvm_nf *nf;

        if (!ctx || !ctx->onvm_control)
                return 0;
        nf = service_nf(ctx->onvm_control, service_id);
        return nf && nf->rx_q ? rte_ring_free_count(nf->rx_q) : 0;
}

unsigned
combined_onvm_enqueue_service(struct afxdp_manager_ctx *ctx,
                              uint16_t service_id,
                              struct rte_mbuf **pkts, unsigned count) {
        struct onvm_nf *target = NULL;
        unsigned sent = 0;

        if (ctx && ctx->onvm_control)
                target = service_nf(ctx->onvm_control, service_id);
        if (target && target->rx_q)
                sent = rte_ring_enqueue_burst(target->rx_q, (void **)pkts,
                                              count, NULL);
        for (unsigned i = sent; i < count; i++)
                rte_pktmbuf_free(pkts[i]);
        if (target) {
                ONVM_STAT_ADD(target, rx, sent);
                ONVM_STAT_ADD(target, rx_drop, count - sent);
        }
        return sent;
}

unsigned
combined_onvm_enqueue_ingress(struct afxdp_manager_ctx *ctx,
                              struct rte_mbuf **pkts, unsigned count) {
        return combined_onvm_enqueue_service(ctx, 1, pkts, count);
}

/*
 * Hand a run of packets from one NF to the next in a single burst. The target
 * ring and the target's counters are written once per run instead of once per
 * packet: each per-packet multi-producer enqueue and locked counter add moves
 * a cache line that the target NF is writing on another core, which at a few
 * Mpps is enough to make this thread the chain's bottleneck.
 */
static void
forward_run(struct onvm_nf *source, struct onvm_nf *target,
            struct rte_mbuf **run, unsigned count) {
        unsigned sent;

        if (count == 0)
                return;
        sent = rte_ring_enqueue_burst(target->rx_q, (void **)run, count, NULL);
        for (unsigned i = sent; i < count; i++)
                rte_pktmbuf_free(run[i]);
        if (sent)
                ONVM_STAT_ADD(target, rx, sent);
        if (count - sent)
                ONVM_STAT_ADD(source, tx_drop, count - sent);
}

unsigned
combined_onvm_dequeue_egress(struct afxdp_manager_ctx *ctx,
                             struct rte_mbuf **pkts, unsigned max_count) {
        struct combined_onvm_control *ctl = ctx->onvm_control;
        unsigned out = 0;
        uint16_t limit = __atomic_load_n(&ctl->scan_limit, __ATOMIC_ACQUIRE);

        if (limit > MAX_NFS)
                limit = MAX_NFS;
        for (uint16_t id = 1; id < limit && out < max_count; id++) {
                struct onvm_nf *nf = &ctl->nfs[id];
                struct rte_mbuf *batch[COMBINED_DPDK_BATCH_SIZE];
                struct rte_mbuf *o2a[COMBINED_DPDK_BATCH_SIZE];
                struct rte_mbuf *run[COMBINED_DPDK_BATCH_SIZE];
                struct onvm_nf *run_target = NULL;
                unsigned run_count = 0;
                unsigned o2a_count = 0;
                unsigned dropped = 0;
                unsigned n;
                if (__atomic_load_n(&nf->status, __ATOMIC_ACQUIRE) != NF_RUNNING ||
                    !nf->tx_q)
                        continue;
                n = rte_ring_dequeue_burst(nf->tx_q, (void **)batch,
                                           COMBINED_DPDK_BATCH_SIZE, NULL);
                AFXDP_DEMAND_MOVED(n);  /* -DAFXDP_PROFILE_DEMAND only */
                for (unsigned i = 0; i < n; i++) {
                        struct rte_mbuf *m = batch[i];
                        struct onvm_pkt_meta *meta = onvm_get_pkt_meta(m);
                        struct onvm_nf *target = NULL;

                        meta->owner = 0; /* the manager holds it now */

                        /* The configured manager-side crossing decision
                         * precedes ordinary TONF/NEXT/OUT routing. DROP and
                         * already-crossed packets retain their normal meaning. */
                        if (crosschain_should_o2a(ctx, nf->service_id, m)) {
                                o2a[o2a_count++] = m;
                                continue;
                        }
                        if (meta->action == ONVM_NF_ACTION_TONF)
                                target = service_nf(ctl, meta->destination);
                        else if (meta->action == ONVM_NF_ACTION_NEXT) {
                                unsigned next = (unsigned)meta->chain_index + 1;
                                if (next <= ctl->default_chain->chain_length) {
                                        meta->chain_index = (uint8_t)next;
                                        target = service_nf(
                                                ctl,
                                                ctl->default_chain->sc[next].destination);
                                } else {
                                        meta->action = ONVM_NF_ACTION_OUT;
                                }
                        }
                        if (target) {
                                /* Consecutive packets for one target form a
                                 * run; order within a target is preserved. */
                                if (target != run_target) {
                                        if (run_target)
                                                forward_run(nf, run_target, run,
                                                            run_count);
                                        run_target = target;
                                        run_count = 0;
                                }
                                run[run_count++] = m;
                        } else if (meta->action == ONVM_NF_ACTION_OUT &&
                                   out < max_count) {
                                pkts[out++] = m;
                        } else if (meta->action == ONVM_NF_ACTION_DROP) {
                                /* The NF dropped it (counted there) and handed
                                 * the frame back here: NFs never free frames
                                 * themselves while recovery is active. */
                                rte_pktmbuf_free(m);
                        } else {
                                dropped++;
                                rte_pktmbuf_free(m);
                        }
                }
                if (run_target)
                        forward_run(nf, run_target, run, run_count);
                if (dropped)
                        ONVM_STAT_ADD(nf, tx_drop, dropped);
                if (o2a_count > 0)
                        (void)crosschain_export_o2a(ctx, nf->service_id,
                                                    o2a, o2a_count);
        }
        return out;
}

void
combined_onvm_print_stats(const struct afxdp_manager_ctx *ctx, bool json) {
        const struct combined_onvm_control *ctl = ctx->onvm_control;
        if (!ctl)
                return;
        if (json) {
                unsigned mbuf_available = ctx->dpdk_mempool
                        ? rte_mempool_avail_count(ctx->dpdk_mempool) : 0;
                unsigned mbuf_in_use = ctx->dpdk_mempool
                        ? rte_mempool_in_use_count(ctx->dpdk_mempool) : 0;
                printf("{\"onvm_ready\":%s,\"running_nfs\":%u,"
                       "\"mbuf_available\":%u,\"mbuf_in_use\":%u}\n",
                       ctl->running >= ctl->expected_nfs ? "true" : "false",
                       ctl->running, mbuf_available, mbuf_in_use);
                for (uint16_t id = 1; ctl->nfs && id < MAX_NFS; id++) {
                        const struct onvm_nf *nf = &ctl->nfs[id];
                        if (nf->status != NF_RUNNING)
                                continue;
                        printf("{\"onvm_nf\":%u,\"service\":%u,"
                               "\"core\":%u,\"ready\":true,"
                               "\"rx_packets\":%lu,\"tx_packets\":%lu,"
                               "\"rx_drops\":%lu,\"tx_drops\":%lu,"
                               "\"rx_ring_depth\":%u,\"tx_ring_depth\":%u}\n",
                               id, nf->service_id, nf->thread_info.core,
                               ONVM_STAT_LOAD(nf, rx), ONVM_STAT_LOAD(nf, tx),
                               ONVM_STAT_LOAD(nf, rx_drop),
                               ONVM_STAT_LOAD(nf, tx_drop),
                               rte_ring_count(nf->rx_q),
                               rte_ring_count(nf->tx_q));
                }
                return;
        }
        printf("ONVM control: %u/%u expected NFs ready\n",
               ctl->running, ctl->expected_nfs);
        for (uint16_t id = 1; ctl->nfs && id < MAX_NFS; id++) {
                const struct onvm_nf *nf = &ctl->nfs[id];
                if (nf->status == NF_RUNNING)
                        printf("  NF %u service %u core %u RX=%lu TX=%lu drops=%lu\n",
                               id, nf->service_id, nf->thread_info.core,
                               ONVM_STAT_LOAD(nf, rx),
                               ONVM_STAT_LOAD(nf, tx),
                               ONVM_STAT_LOAD(nf, rx_drop) +
                                       ONVM_STAT_LOAD(nf, tx_drop));
        }
}

void
combined_onvm_control_cleanup(struct afxdp_manager_ctx *ctx) {
        struct combined_onvm_control *ctl = ctx->onvm_control;
        if (!ctl)
                return;
        for (uint16_t id = 1; ctl->nfs && id < MAX_NFS; id++) {
                struct onvm_nf *nf = &ctl->nfs[id];
                if (nf->status == NF_RUNNING && nf->msg_q) {
                        struct onvm_nf_msg *msg;
                        if (rte_mempool_get(ctl->msg_pool, (void **)&msg) == 0) {
                                msg->msg_type = MSG_STOP;
                                msg->msg_data = NULL;
                                if (rte_ring_enqueue(nf->msg_q, msg) != 0)
                                        rte_mempool_put(ctl->msg_pool, msg);
                        }
                }
        }
        for (unsigned i = 0; i < ctl->expected_nfs; i++) {
                if (ctl->children[i].pid <= 0)
                        continue;
                for (unsigned tries = 0; tries < 50; tries++) {
                        process_messages(ctl);
                        if (waitpid(ctl->children[i].pid, NULL, WNOHANG) > 0) {
                                ctl->children[i].pid = 0;
                                break;
                        }
                        usleep(10000);
                }
                if (ctl->children[i].pid > 0) {
                        kill(ctl->children[i].pid, SIGTERM);
                        waitpid(ctl->children[i].pid, NULL, 0);
                }
        }
        for (uint16_t id = 1; ctl->nfs && id < MAX_NFS; id++)
                stop_nf(ctl, &ctl->nfs[id], "shutdown");
        if (ctl->incoming) rte_ring_free(ctl->incoming);
        if (ctl->msg_pool) rte_mempool_free(ctl->msg_pool);
        if (ctl->nf_cfg_pool) rte_mempool_free(ctl->nf_cfg_pool);
        if (ctl->default_chain) rte_free(ctl->default_chain);
        for (uint16_t i = 0; ctl->services && i < MAX_SERVICES; i++)
                if (ctl->services && ctl->services[i]) rte_free(ctl->services[i]);
        free(ctl);
        ctx->onvm_control = NULL;
}
