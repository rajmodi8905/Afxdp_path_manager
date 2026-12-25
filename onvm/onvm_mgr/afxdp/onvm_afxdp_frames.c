/* SPDX-License-Identifier: BSD-3-Clause */
#include "onvm_afxdp.h"

#include <linux/bpf.h>
#include <rte_mbuf.h>
#include <rte_mempool.h>
#include <rte_ring.h>
#include <sys/syscall.h>
#include <unistd.h>

static bool
afxdp_log_sparse(uint64_t occurrence) {
        return occurrence <= 8 || (occurrence & (occurrence - 1)) == 0;
}

/* RX descriptors point at packet data, not necessarily at the beginning of
 * the UMEM frame supplied on the fill ring: the kernel advances an aligned
 * fill address by XDP_PACKET_HEADROOM, and with zero copy an ONVM NF may move
 * the data start inside the frame (header push/pop). Keep descriptor addresses
 * unchanged for packet access and TX, but canonicalize them to the frame base
 * (aligned UMEM mode) before frame ownership/state accounting. */
bool
afxdp_umem_addr_to_frame(uint64_t addr, uint64_t *frame) {
        uint64_t extracted = xsk_umem__extract_addr(addr);
        uint64_t encoded_offset = xsk_umem__extract_offset(addr);
        uint64_t data_addr;
        uint64_t frame_offset;

        if (encoded_offset > UINT64_MAX - extracted)
                return false;
        data_addr = extracted + encoded_offset;
        if (data_addr >= AFXDP_UMEM_TOTAL_BYTES)
                return false;

        frame_offset = data_addr % AFXDP_FRAME_SIZE;

        if (!frame)
                return false;
        *frame = data_addr - frame_offset;
        return true;
}

bool
afxdp_addr_belongs_to_socket(const struct afxdp_socket_info *xsk,
                             uint64_t data_addr) {
        uint64_t frame_base;

        return xsk && afxdp_umem_addr_to_frame(data_addr, &frame_base) &&
               afxdp_frame_belongs_to_slice(xsk, frame_base);
}

/* Socket whose slice (and allocator) owns this frame: xsk or its peer. */
struct afxdp_socket_info *
afxdp_frame_home_socket(struct afxdp_socket_info *xsk, uint64_t data_addr) {
        uint64_t frame_base;

        if (!xsk || !afxdp_umem_addr_to_frame(data_addr, &frame_base))
                return NULL;
        if (afxdp_frame_belongs_to_slice(xsk, frame_base))
                return xsk;
        if (xsk->peer && afxdp_frame_belongs_to_slice(xsk->peer, frame_base))
                return xsk->peer;
        return NULL;
}

/* The permanent pinned mbuf of a frame (zero-copy mode), or NULL. */
void *
afxdp_frame_mbuf(struct afxdp_socket_info *xsk, uint64_t data_addr) {
        struct afxdp_socket_info *home = afxdp_frame_home_socket(xsk, data_addr);
        uint64_t frame_base;

        if (!home || !home->frame_mbuf ||
            !afxdp_umem_addr_to_frame(data_addr, &frame_base))
                return NULL;
        return home->frame_mbuf[(frame_base - home->slice_byte_start) /
                                AFXDP_FRAME_SIZE];
}

/*
 * Zero-copy boundary guard. Accept an mbuf only if it is exactly one UMEM
 * frame's permanent pinned mbuf, in a shape one AF_XDP descriptor can carry:
 * one segment, sole reference, no live clone, data inside the frame. Returns
 * 0 and the descriptor address (frame + data_off), or a negative reason. It
 * never copies; callers drop what it refuses.
 */
int
afxdp_zc_mbuf_to_frame(struct afxdp_socket_info *xsk, const void *mbuf,
                       uint64_t *data_addr) {
        const struct rte_mbuf *m = mbuf;
        struct afxdp_socket_info *home;
        uintptr_t base;
        uintptr_t buf;
        uint64_t frame;

        if (!xsk || !m || !data_addr)
                return -EINVAL;
        if (m->nb_segs != 1 || m->next != NULL)
                return -EMLINK;
        if (rte_mbuf_refcnt_read(m) != 1)
                return -EBUSY;
        if (!RTE_MBUF_HAS_EXTBUF(m) || !RTE_MBUF_HAS_PINNED_EXTBUF(m) ||
            rte_mbuf_ext_refcnt_read(m->shinfo) != 1)
                return -ENOTSUP;
        base = (uintptr_t)xsk->umem->buffer;
        buf = (uintptr_t)m->buf_addr;
        if (buf < base || buf - base >= AFXDP_UMEM_TOTAL_BYTES ||
            (buf - base) % AFXDP_FRAME_SIZE != 0)
                return -EFAULT;
        frame = (uint64_t)(buf - base);
        home = afxdp_frame_belongs_to_slice(xsk, frame) ? xsk :
               (xsk->peer && afxdp_frame_belongs_to_slice(xsk->peer, frame)
                ? xsk->peer : NULL);
        /* Pool + pinned buffer inside that pool's slice identify the frame's
         * permanent mbuf: a pinned buffer can never be re-attached. */
        if (!home || m->pool != home->frame_pool)
                return -EXDEV;
#ifdef AFXDP_VALIDATION
        if (home->frame_mbuf[(frame - home->slice_byte_start) /
                             AFXDP_FRAME_SIZE] != m)
                return -EXDEV;
#endif
        if (m->data_len == 0 || m->data_len != m->pkt_len ||
            m->buf_len > AFXDP_FRAME_SIZE ||
            (uint32_t)m->data_off + m->data_len > m->buf_len)
                return -ERANGE;
        *data_addr = frame + m->data_off;
        return 0;
}

uint32_t
afxdp_frames_available(const struct afxdp_socket_info *xsk) {
        if (!xsk)
                return 0;
        if (xsk->frame_pool)
                return rte_mempool_avail_count(
                        (const struct rte_mempool *)xsk->frame_pool);
        return xsk->umem_frame_ring
                ? rte_ring_count((const struct rte_ring *)xsk->umem_frame_ring)
                : 0;
}

/* Partial-burst get from a mempool (rte_mempool_get_bulk is all-or-nothing). */
static uint32_t
frame_pool_get(struct rte_mempool *pool, void **objs, uint32_t count) {
        uint32_t n;

        if (rte_mempool_get_bulk(pool, objs, count) == 0)
                return count;
        n = rte_mempool_avail_count(pool);
        if (n > count)
                n = count;
        while (n > 0 && rte_mempool_get_bulk(pool, objs, n) != 0)
                n /= 2;
        return n;
}

uint64_t
afxdp_alloc_umem_frame(struct afxdp_socket_info *xsk) {
        uint64_t frame = AFXDP_INVALID_UMEM_FRAME;

        if (afxdp_alloc_umem_frames(xsk, &frame, 1) != 1)
                return AFXDP_INVALID_UMEM_FRAME;
        return frame;
}

uint32_t
afxdp_alloc_umem_frames(struct afxdp_socket_info *xsk,
                        uint64_t *frames, uint32_t count) {
        void *addr_ptrs[AFXDP_RX_BATCH_SIZE];
        uint32_t dequeued;
        uint32_t accepted = 0;

        if (count == 0)
                return 0;
        if (count > AFXDP_RX_BATCH_SIZE)
                count = AFXDP_RX_BATCH_SIZE;

        if (xsk->frame_pool)
                dequeued = frame_pool_get(
                        (struct rte_mempool *)xsk->frame_pool, addr_ptrs,
                        count);
        else
                dequeued = rte_ring_dequeue_burst(
                        (struct rte_ring *)xsk->umem_frame_ring,
                        addr_ptrs, count, NULL);
        if (dequeued < count)
                AFXDP_COUNTER_ADD(&xsk->stats, allocator_exhausted,
                                  count - dequeued);

        for (uint32_t i = 0; i < dequeued; i++) {
                uint64_t frame = xsk->frame_pool
                        ? (uint64_t)((uintptr_t)((struct rte_mbuf *)
                                                 addr_ptrs[i])->buf_addr -
                                     (uintptr_t)xsk->umem->buffer)
                        : (uint64_t)(uintptr_t)addr_ptrs[i];

                if (!afxdp_frame_belongs_to_slice(xsk, frame)) {
                        AFXDP_COUNTER_INC(&xsk->stats, invalid_frame_returns);
                        uint64_t errors = AFXDP_COUNTER_LOAD(
                                &xsk->stats, invalid_frame_returns);
                        if (afxdp_log_sparse(errors))
                                AFXDP_LOG_ERR("%s allocator produced invalid "
                                              "frame 0x%lx (occurrence=%lu)",
                                              xsk->role_name,
                                              (unsigned long)frame,
                                              (unsigned long)errors);
                        continue;
                }
#ifdef AFXDP_VALIDATION
                uint32_t index = (uint32_t)((frame - xsk->slice_byte_start) /
                                            AFXDP_FRAME_SIZE);
                uint8_t old = AFXDP_FRAME_FREE;
                bool allocated = __atomic_compare_exchange_n(
                        &xsk->frame_validation[index].state, &old,
                        AFXDP_FRAME_ALLOCATED, false,
                        __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE);
                /* DPDK_OWNED: an NF freed the frame's mbuf straight into
                 * the pool, bypassing the manager's free path. */
                if (!allocated && old == AFXDP_FRAME_DPDK_OWNED)
                        allocated = __atomic_compare_exchange_n(
                                &xsk->frame_validation[index].state, &old,
                                AFXDP_FRAME_ALLOCATED, false,
                                __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE);
                if (!allocated) {
                        AFXDP_COUNTER_INC(&xsk->stats,
                                          illegal_frame_transitions);
                        uint64_t errors = AFXDP_COUNTER_LOAD(
                                &xsk->stats, illegal_frame_transitions);
                        if (afxdp_log_sparse(errors))
                                AFXDP_LOG_ERR("%s allocator expected FREE for "
                                              "0x%lx but found state %u "
                                              "(occurrence=%lu)",
                                              xsk->role_name,
                                              (unsigned long)frame, old,
                                              (unsigned long)errors);
                        /* A duplicate allocator entry is unsafe to return.
                         * Preserve the live owner's state and fail the audit. */
                        continue;
                }
#endif
                frames[accepted++] = frame;
        }
        return accepted;
}

#ifdef AFXDP_VALIDATION
bool
afxdp_frame_transition(struct afxdp_socket_info *xsk, uint64_t frame,
                       enum afxdp_frame_state expected,
                       enum afxdp_frame_state next) {
        uint64_t frame_base;
        uint32_t index;
        uint8_t wanted = (uint8_t)expected;

        if (afxdp_umem_addr_to_frame(frame, &frame_base) &&
            !afxdp_frame_belongs_to_slice(xsk, frame_base) && xsk->peer &&
            afxdp_frame_belongs_to_slice(xsk->peer, frame_base))
                xsk = xsk->peer; /* zero copy: validate in the home slice */
        if (!afxdp_umem_addr_to_frame(frame, &frame_base) ||
            !afxdp_frame_belongs_to_slice(xsk, frame_base)) {
                AFXDP_COUNTER_INC(&xsk->stats, illegal_frame_transitions);
                uint64_t errors = AFXDP_COUNTER_LOAD(
                        &xsk->stats, illegal_frame_transitions);
                if (afxdp_log_sparse(errors))
                        AFXDP_LOG_ERR("%s rejected transition for invalid frame "
                                      "0x%lx (occurrence=%lu)",
                                      xsk->role_name, (unsigned long)frame,
                                      (unsigned long)errors);
                return false;
        }
        index = (uint32_t)((frame_base - xsk->slice_byte_start) /
                           AFXDP_FRAME_SIZE);
        if (!__atomic_compare_exchange_n(&xsk->frame_validation[index].state,
                                         &wanted,
                                         (uint8_t)next, false,
                                         __ATOMIC_ACQ_REL,
                                         __ATOMIC_ACQUIRE)) {
                AFXDP_COUNTER_INC(&xsk->stats, illegal_frame_transitions);
                uint64_t errors = AFXDP_COUNTER_LOAD(
                        &xsk->stats, illegal_frame_transitions);
                if (afxdp_log_sparse(errors))
                        AFXDP_LOG_ERR("%s illegal frame transition for 0x%lx: "
                                      "expected=%u actual=%u next=%u "
                                      "last_free_state=%u last_free_tid=%u "
                                      "current_tid=%ld (occurrence=%lu)",
                                      xsk->role_name, (unsigned long)frame,
                                      expected, wanted, next,
                                      xsk->frame_validation[index].last_free_state,
                                      xsk->frame_validation[index].last_free_tid,
                                      syscall(SYS_gettid),
                                      (unsigned long)errors);
                return false;
        }
        return true;
}
#endif

void
afxdp_free_umem_frame(struct afxdp_socket_info *xsk, uint64_t frame) {
        (void)afxdp_free_umem_frames(xsk, &frame, 1);
}

uint32_t
afxdp_free_umem_frames(struct afxdp_socket_info *xsk,
                       const uint64_t *frames, uint32_t count) {
        void *frame_ptrs[AFXDP_RX_BATCH_SIZE];
        uint64_t peer_frames[AFXDP_RX_BATCH_SIZE];
#ifdef AFXDP_VALIDATION
        uint64_t frame_bases[AFXDP_RX_BATCH_SIZE];
#endif
        uint32_t valid = 0;
        uint32_t peer_count = 0;
        uint32_t peer_returned = 0;
        uint32_t enqueued;
        AFXDP_INGRESS_NOW_DECL(ingress_now);

        if (count == 0)
                return 0;
        if (count > AFXDP_RX_BATCH_SIZE)
                count = AFXDP_RX_BATCH_SIZE;

        for (uint32_t i = 0; i < count; i++) {
                uint64_t frame = frames[i];
                uint64_t frame_base;
                uint32_t index;

                if (!afxdp_umem_addr_to_frame(frame, &frame_base)) {
                        AFXDP_COUNTER_INC(&xsk->stats, invalid_frame_returns);
                        uint64_t errors = AFXDP_COUNTER_LOAD(
                                &xsk->stats, invalid_frame_returns);
                        if (afxdp_log_sparse(errors))
                                AFXDP_LOG_ERR("%s rejected invalid frame address "
                                              "0x%lx (occurrence=%lu)",
                                              xsk->role_name,
                                              (unsigned long)frame,
                                              (unsigned long)errors);
                        continue;
                }
                if (!afxdp_frame_belongs_to_slice(xsk, frame_base) &&
                    xsk->peer &&
                    afxdp_frame_belongs_to_slice(xsk->peer, frame_base)) {
                        /* Zero copy: a frame of the other slice (sent or
                         * dropped on this side) goes home to its own pool. */
                        peer_frames[peer_count++] = frame_base;
                        continue;
                }
                if (!afxdp_frame_belongs_to_slice(xsk, frame_base)) {
                        AFXDP_COUNTER_INC(&xsk->stats, wrong_slice_returns);
                        uint64_t errors = AFXDP_COUNTER_LOAD(
                                &xsk->stats, wrong_slice_returns);
                        if (afxdp_log_sparse(errors))
                                AFXDP_LOG_ERR("%s rejected wrong-slice frame "
                                              "address 0x%lx (occurrence=%lu)",
                                              xsk->role_name,
                                              (unsigned long)frame,
                                              (unsigned long)errors);
                        continue;
                }

                index = (uint32_t)((frame_base - xsk->slice_byte_start) /
                                   AFXDP_FRAME_SIZE);
#ifdef AFXDP_VALIDATION
                uint8_t old = __atomic_exchange_n(
                                                  &xsk->frame_validation[index].state,
                                                  AFXDP_FRAME_FREE,
                                                  __ATOMIC_ACQ_REL);
                if (old == AFXDP_FRAME_FREE) {
                        AFXDP_COUNTER_INC(&xsk->stats, duplicate_frame_returns);
                        uint64_t errors = AFXDP_COUNTER_LOAD(
                                &xsk->stats, duplicate_frame_returns);
                        if (afxdp_log_sparse(errors))
                                AFXDP_LOG_ERR("%s rejected duplicate frame "
                                              "return 0x%lx (occurrence=%lu)",
                                              xsk->role_name,
                                              (unsigned long)frame,
                                              (unsigned long)errors);
                        continue;
                }
                if (old == AFXDP_FRAME_FILL || old == AFXDP_FRAME_TX) {
                        __atomic_store_n(&xsk->frame_validation[index].state,
                                         old,
                                         __ATOMIC_RELEASE);
                        AFXDP_COUNTER_INC(&xsk->stats,
                                          illegal_frame_transitions);
                        uint64_t errors = AFXDP_COUNTER_LOAD(
                                &xsk->stats, illegal_frame_transitions);
                        if (afxdp_log_sparse(errors))
                                AFXDP_LOG_ERR("%s rejected return of in-flight "
                                              "frame 0x%lx in state %u "
                                              "(occurrence=%lu)",
                                              xsk->role_name,
                                              (unsigned long)frame, old,
                                              (unsigned long)errors);
                        continue;
                }
                xsk->frame_validation[index].last_free_state = old;
                xsk->frame_validation[index].last_free_tid =
                        (uint32_t)syscall(SYS_gettid);
#else
                (void)index;
#endif
#ifdef AFXDP_VALIDATION
                frame_bases[valid] = frame_base;
#endif
                AFXDP_INGRESS_RETURN(xsk, xsk->slice_start + index,
                                     &ingress_now);
                if (xsk->frame_pool) {
                        struct rte_mbuf *m = xsk->frame_mbuf[index];
#ifdef AFXDP_VALIDATION
                        /* Every path that hands a frame back here keeps its
                         * mbuf in raw-free state (the zero-copy guard enforces
                         * it); verify that in validation builds. */
                        if (m->next != NULL || m->nb_segs != 1 ||
                            rte_mbuf_refcnt_read(m) != 1)
                                AFXDP_COUNTER_INC(&xsk->stats,
                                                  illegal_frame_transitions);
                        m->next = NULL;
                        m->nb_segs = 1;
                        rte_mbuf_refcnt_set(m, 1);
#endif
                        frame_ptrs[valid++] = m;
                } else {
                        frame_ptrs[valid++] = (void *)(uintptr_t)frame_base;
                }
        }

        if (peer_count > 0)
                peer_returned = afxdp_free_umem_frames(xsk->peer, peer_frames,
                                                       peer_count);
        if (valid == 0)
                return peer_returned;

        if (xsk->frame_pool) {
                /* Exactly one mbuf per frame and a pool of exactly the slice
                 * size: a put cannot fail. */
                rte_mempool_put_bulk((struct rte_mempool *)xsk->frame_pool,
                                     frame_ptrs, valid);
                enqueued = valid;
        } else {
                enqueued = rte_ring_enqueue_burst(
                        (struct rte_ring *)xsk->umem_frame_ring,
                        frame_ptrs, valid, NULL);
        }
        if (enqueued != valid) {
#ifdef AFXDP_VALIDATION
                for (uint32_t i = enqueued; i < valid; i++) {
                        uint32_t index = (uint32_t)(
                                (frame_bases[i] - xsk->slice_byte_start) /
                                AFXDP_FRAME_SIZE);
                        __atomic_store_n(&xsk->frame_validation[index].state,
                                         AFXDP_FRAME_ALLOCATED,
                                         __ATOMIC_RELEASE);
                }
#endif
                AFXDP_COUNTER_ADD(&xsk->stats, invalid_frame_returns,
                                  valid - enqueued);
                uint64_t errors = AFXDP_COUNTER_LOAD(&xsk->stats,
                                                     invalid_frame_returns);
                if (afxdp_log_sparse(errors))
                        AFXDP_LOG_ERR("%s frame allocator overflow: returned "
                                      "%u of %u (occurrence=%lu; further "
                                      "reports sparse)",
                                      xsk->role_name, enqueued, valid,
                                      (unsigned long)errors);
        }
        return enqueued + peer_returned;
}
