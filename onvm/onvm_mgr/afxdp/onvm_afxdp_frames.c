#include "onvm_afxdp.h"

#include <linux/bpf.h>
#include <rte_ring.h>
#include <sys/syscall.h>
#include <unistd.h>

static bool
afxdp_log_sparse(uint64_t occurrence) {
        return occurrence <= 8 || (occurrence & (occurrence - 1)) == 0;
}

/* RX descriptors point at packet data, not necessarily at the beginning of
 * the UMEM frame supplied on the fill ring.  With this XDP program (which does
 * not adjust the packet head), the kernel advances an aligned fill address by
 * XDP_PACKET_HEADROOM.  Keep descriptor addresses unchanged for packet access
 * and TX, but canonicalize them before frame ownership/state accounting. */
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
        if (frame_offset != 0 && frame_offset != XDP_PACKET_HEADROOM)
                return false;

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
        void *addr_ptrs[AFXDP_FILL_RING_SIZE];
        uint32_t dequeued;
        uint32_t accepted = 0;

        if (count == 0)
                return 0;
        if (count > AFXDP_FILL_RING_SIZE)
                count = AFXDP_FILL_RING_SIZE;

        dequeued = rte_ring_dequeue_burst(
                (struct rte_ring *)xsk->umem_frame_ring,
                addr_ptrs, count, NULL);
        if (dequeued < count)
                AFXDP_COUNTER_ADD(&xsk->stats, allocator_exhausted,
                                  count - dequeued);

        for (uint32_t i = 0; i < dequeued; i++) {
                uint64_t frame = (uint64_t)(uintptr_t)addr_ptrs[i];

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
                uint8_t old = __atomic_exchange_n(
                                                  &xsk->frame_validation[index].state,
                                                  AFXDP_FRAME_ALLOCATED,
                                                  __ATOMIC_ACQ_REL);
                if (old != AFXDP_FRAME_FREE) {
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
        void *frame_ptrs[AFXDP_COMP_RING_SIZE];
#ifdef AFXDP_VALIDATION
        uint64_t frame_bases[AFXDP_COMP_RING_SIZE];
#endif
        uint32_t valid = 0;
        uint32_t enqueued;

        if (count == 0)
                return 0;
        if (count > AFXDP_COMP_RING_SIZE)
                count = AFXDP_COMP_RING_SIZE;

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
                frame_ptrs[valid++] = (void *)(uintptr_t)frame_base;
        }

        if (valid == 0)
                return 0;

        enqueued = rte_ring_enqueue_burst(
                (struct rte_ring *)xsk->umem_frame_ring,
                frame_ptrs, valid, NULL);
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
        return enqueued;
}
