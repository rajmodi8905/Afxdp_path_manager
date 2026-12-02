#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include <rte_eal.h>
#include <rte_mbuf.h>
#include <rte_ring.h>

#include "onvm_afxdp.h"
#include "onvm_combined_copy.h"

static void
fill_pattern(uint8_t *buffer, size_t length, uint8_t seed) {
        for (size_t i = 0; i < length; i++)
                buffer[i] = (uint8_t)(seed + i);
}

int
main(int argc, char **argv) {
        struct rte_mempool *pool;
        struct rte_mbuf *mbuf;
        uint8_t source[COMBINED_MAX_PACKET_SIZE + 1];
        uint8_t destination[COMBINED_MAX_PACKET_SIZE];
        int eal_args;

        eal_args = rte_eal_init(argc, argv);
        assert(eal_args >= 0);
        pool = rte_pktmbuf_pool_create("combined_copy_test_pool", 127, 0, 0,
                                       RTE_MBUF_DEFAULT_BUF_SIZE,
                                       rte_socket_id());
        assert(pool != NULL);
        fill_pattern(source, sizeof(source), 17);

        mbuf = rte_pktmbuf_alloc(pool);
        assert(mbuf != NULL);
        assert(combined_copy_frame_to_mbuf(mbuf, source, 0) == -EINVAL);
        assert(combined_copy_frame_to_mbuf(
                       mbuf, source, COMBINED_MAX_PACKET_SIZE + 1) == -EMSGSIZE);
        assert(combined_copy_frame_to_mbuf(mbuf, source, 128) == 0);
        assert(rte_pktmbuf_pkt_len(mbuf) == 128);
        assert(memcmp(rte_pktmbuf_mtod(mbuf, void *), source, 128) == 0);
        memset(destination, 0, sizeof(destination));
        assert(combined_copy_mbuf_to_frame(
                       mbuf, destination, sizeof(destination)) == 128);
        assert(memcmp(destination, source, 128) == 0);
        rte_pktmbuf_free(mbuf);

        mbuf = rte_pktmbuf_alloc(pool);
        assert(mbuf != NULL);
        assert(combined_copy_frame_to_mbuf(
                       mbuf, source, COMBINED_MAX_PACKET_SIZE) == 0);
        assert(combined_copy_mbuf_to_frame(
                       mbuf, destination, sizeof(destination)) ==
               (int)COMBINED_MAX_PACKET_SIZE);
        assert(memcmp(destination, source, sizeof(destination)) == 0);
        assert(combined_copy_mbuf_to_frame(mbuf, destination, 512) == -ENOSPC);
        rte_pktmbuf_free(mbuf);

        /* A deliberately exhausted tailroom path must not alter the packet. */
        mbuf = rte_pktmbuf_alloc(pool);
        assert(mbuf != NULL);
        assert(rte_pktmbuf_append(mbuf, rte_pktmbuf_tailroom(mbuf)) != NULL);
        assert(combined_copy_frame_to_mbuf(mbuf, source, 1) == -ENOSPC);
        rte_pktmbuf_free(mbuf);

        /* Multi-segment input is linearized before the boundary copy. */
        {
                struct rte_mbuf *head = rte_pktmbuf_alloc(pool);
                struct rte_mbuf *tail = rte_pktmbuf_alloc(pool);
                uint8_t *head_data;
                uint8_t *tail_data;
                assert(head != NULL && tail != NULL);
                head_data = (uint8_t *)rte_pktmbuf_append(head, 64);
                tail_data = (uint8_t *)rte_pktmbuf_append(tail, 64);
                assert(head_data != NULL && tail_data != NULL);
                memcpy(head_data, source, 64);
                memcpy(tail_data, source + 64, 64);
                assert(rte_pktmbuf_chain(head, tail) == 0);
                memset(destination, 0, sizeof(destination));
                assert(combined_copy_mbuf_to_frame(
                               head, destination, sizeof(destination)) == 128);
                assert(head->nb_segs == 1);
                assert(memcmp(destination, source, 128) == 0);
                rte_pktmbuf_free(head);
        }

        /* Drain a bounded pool to prove allocation failure is handled by DPDK. */
        {
                struct rte_mbuf *allocated[128];
                unsigned count = 0;
                while (count < 128 &&
                       (allocated[count] = rte_pktmbuf_alloc(pool)) != NULL)
                        count++;
                assert(count > 0 && count < 128);
                for (unsigned i = 0; i < count; i++)
                        rte_pktmbuf_free(allocated[i]);
        }

        /* Frame allocator negative paths and legal ownership transitions. */
        {
                struct afxdp_socket_info socket = { 0 };
                uint64_t frames[4];
                const uint64_t start = (uint64_t)AFXDP_SLICE_B_START *
                                       AFXDP_FRAME_SIZE;
                socket.slice_start = AFXDP_SLICE_B_START;
                socket.slice_frame_count = 4;
                socket.slice_byte_start = start;
                socket.slice_byte_end = start + 4 * AFXDP_FRAME_SIZE;
                socket.role_name = "unit/Slice B";
                socket.frame_validation = calloc(
                        4, sizeof(*socket.frame_validation));
                socket.umem_frame_ring = rte_ring_create(
                        "combined_frame_test_ring", 8, rte_socket_id(), 0);
                assert(socket.frame_validation != NULL);
                assert(socket.umem_frame_ring != NULL);
                for (unsigned i = 0; i < 4; i++)
                        assert(rte_ring_enqueue(socket.umem_frame_ring,
                                                (void *)(uintptr_t)(
                                                        start + i *
                                                        AFXDP_FRAME_SIZE)) == 0);
                for (unsigned i = 0; i < 4; i++) {
                        frames[i] = afxdp_alloc_umem_frame(&socket);
                        assert(frames[i] == start + i * AFXDP_FRAME_SIZE);
                }
                assert(afxdp_alloc_umem_frame(&socket) ==
                       AFXDP_INVALID_UMEM_FRAME);
                assert(AFXDP_COUNTER_LOAD(&socket.stats,
                                          allocator_exhausted) == 1);

                afxdp_free_umem_frame(&socket, frames[0]);
                afxdp_free_umem_frame(&socket, frames[0]);
                assert(AFXDP_COUNTER_LOAD(&socket.stats,
                                          duplicate_frame_returns) == 1);
                afxdp_free_umem_frame(&socket, start - AFXDP_FRAME_SIZE);
                assert(AFXDP_COUNTER_LOAD(&socket.stats,
                                          wrong_slice_returns) == 1);
                /* Any address inside the UMEM canonicalizes to its frame
                 * (zero copy lets NFs move data_off); outside it is invalid. */
                afxdp_free_umem_frame(&socket, AFXDP_UMEM_TOTAL_BYTES + 1);
                assert(AFXDP_COUNTER_LOAD(&socket.stats,
                                          invalid_frame_returns) == 1);

                assert(afxdp_frame_transition(
                        &socket, frames[1], AFXDP_FRAME_ALLOCATED,
                        AFXDP_FRAME_FILL));
                afxdp_free_umem_frame(&socket, frames[1]);
                assert(AFXDP_COUNTER_LOAD(&socket.stats,
                                          illegal_frame_transitions) == 1);
                assert(afxdp_frame_transition(
                        &socket, frames[1] + XDP_PACKET_HEADROOM,
                        AFXDP_FRAME_FILL,
                        AFXDP_FRAME_RX));
                assert(afxdp_frame_transition(
                        &socket, frames[1] + XDP_PACKET_HEADROOM,
                        AFXDP_FRAME_RX,
                        AFXDP_FRAME_NATIVE_NF));
                afxdp_free_umem_frame(&socket,
                                      frames[1] + XDP_PACKET_HEADROOM);

                assert(afxdp_frame_transition(
                        &socket, frames[2], AFXDP_FRAME_ALLOCATED,
                        AFXDP_FRAME_TX));
                assert(afxdp_frame_transition(
                        &socket, frames[2], AFXDP_FRAME_TX,
                        AFXDP_FRAME_COMPLETION));
                afxdp_free_umem_frame(&socket, frames[2]);
                afxdp_free_umem_frame(&socket, frames[3]);
                assert(rte_ring_count(socket.umem_frame_ring) == 4);
                rte_ring_free(socket.umem_frame_ring);
                free(socket.frame_validation);
        }

        rte_mempool_free(pool);
        assert(rte_eal_cleanup() == 0);
        puts("combined mbuf copy tests: PASS");
        return 0;
}
