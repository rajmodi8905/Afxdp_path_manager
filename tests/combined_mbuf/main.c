/* SPDX-License-Identifier: BSD-3-Clause */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <rte_eal.h>
#include <rte_malloc.h>
#include <rte_mbuf.h>
#include <rte_ring.h>

#include "onvm_afxdp.h"

/*
 * Zero-copy frame allocator tests (no NIC). Two slices of a small UMEM, each
 * with a pinned-external-buffer mbuf pool as its allocator (exactly what the
 * combined manager builds), linked as peers.
 */
#define SLICE_FRAMES 8

static uint8_t *umem;
static struct afxdp_umem_info umem_info;

static void
make_slice(struct afxdp_socket_info *xsk, const char *name, uint32_t first) {
        struct rte_pktmbuf_extmem ext;
        struct rte_mbuf *all[SLICE_FRAMES];
        struct rte_mempool *pool;

        memset(xsk, 0, sizeof(*xsk));
        xsk->umem = &umem_info;
        xsk->role_name = name;
        xsk->slice_start = first;
        xsk->slice_frame_count = SLICE_FRAMES;
        xsk->slice_byte_start = (uint64_t)first * AFXDP_FRAME_SIZE;
        xsk->slice_byte_end = (uint64_t)(first + SLICE_FRAMES) * AFXDP_FRAME_SIZE;
        xsk->frame_validation = calloc(SLICE_FRAMES,
                                       sizeof(*xsk->frame_validation));
        xsk->frame_mbuf = calloc(SLICE_FRAMES, sizeof(void *));
        assert(xsk->frame_validation && xsk->frame_mbuf);
        ext = (struct rte_pktmbuf_extmem){
                .buf_ptr = umem + xsk->slice_byte_start,
                .buf_iova = RTE_BAD_IOVA,
                .buf_len = SLICE_FRAMES * AFXDP_FRAME_SIZE,
                .elt_size = AFXDP_FRAME_SIZE,
        };
        pool = rte_pktmbuf_pool_create_extbuf(name, SLICE_FRAMES, 0, 0,
                                              AFXDP_FRAME_SIZE,
                                              rte_socket_id(), &ext, 1);
        assert(pool != NULL);
        xsk->frame_pool = pool;
        assert(rte_mempool_get_bulk(pool, (void **)all, SLICE_FRAMES) == 0);
        for (unsigned i = 0; i < SLICE_FRAMES; i++) {
                uint64_t frame = (uint64_t)((uint8_t *)all[i]->buf_addr - umem);
                assert(frame % AFXDP_FRAME_SIZE == 0);
                assert(frame >= xsk->slice_byte_start &&
                       frame < xsk->slice_byte_end);
                xsk->frame_mbuf[(frame - xsk->slice_byte_start) /
                                AFXDP_FRAME_SIZE] = all[i];
        }
        rte_mempool_put_bulk(pool, (void **)all, SLICE_FRAMES);
}

static void
test_zero_copy_allocator(void) {
        struct afxdp_socket_info a;
        struct afxdp_socket_info b;
        uint64_t frames[SLICE_FRAMES];
        uint64_t frame_b;
        struct rte_mbuf *m;

        umem = rte_zmalloc("zc_unit_umem", 2 * SLICE_FRAMES * AFXDP_FRAME_SIZE,
                           AFXDP_FRAME_SIZE);
        assert(umem != NULL);
        umem_info.buffer = umem;
        make_slice(&a, "zc_unit_slice_a", 0);
        make_slice(&b, "zc_unit_slice_b", SLICE_FRAMES);
        a.peer = &b;
        b.peer = &a;

        /* Each pool hands out only its own slice's frames, all of them. */
        assert(afxdp_frames_available(&a) == SLICE_FRAMES);
        assert(afxdp_alloc_umem_frames(&a, frames, SLICE_FRAMES) ==
               SLICE_FRAMES);
        for (unsigned i = 0; i < SLICE_FRAMES; i++) {
                assert(afxdp_frame_belongs_to_slice(&a, frames[i]));
                /* the frame's permanent mbuf points exactly at it */
                m = afxdp_frame_mbuf(&a, frames[i]);
                assert(m && (uint8_t *)m->buf_addr == umem + frames[i]);
                assert(RTE_MBUF_HAS_PINNED_EXTBUF(m));
                for (unsigned j = 0; j < i; j++)
                        assert(frames[j] != frames[i]);
        }
        assert(afxdp_alloc_umem_frame(&a) == AFXDP_INVALID_UMEM_FRAME);
        assert(AFXDP_COUNTER_LOAD(&a.stats, allocator_exhausted) == 1);

        /* A frame received at headroom offset still maps to its mbuf. */
        assert(afxdp_frame_mbuf(&a, frames[0] + XDP_PACKET_HEADROOM) ==
               afxdp_frame_mbuf(&a, frames[0]));

        /* Cross-slice: Slice-B frame freed through Slice A's socket (as after
         * an O2A packet's Port-0 TX completion) goes home to Pool B. */
        frame_b = afxdp_alloc_umem_frame(&b);
        assert(frame_b != AFXDP_INVALID_UMEM_FRAME);
        assert(afxdp_frames_available(&b) == SLICE_FRAMES - 1);
        assert(afxdp_frame_home_socket(&a, frame_b) == &b);
        assert(afxdp_frame_mbuf(&a, frame_b) == afxdp_frame_mbuf(&b, frame_b));
        assert(afxdp_frame_transition(&a, frame_b, AFXDP_FRAME_ALLOCATED,
                                      AFXDP_FRAME_TX));
        /* completion on Port 0's CQ, exactly as afxdp_complete_tx does it */
        assert(afxdp_frame_transition(&a, frame_b, AFXDP_FRAME_TX,
                                      AFXDP_FRAME_COMPLETION));
        afxdp_free_umem_frame(&a, frame_b);
        assert(afxdp_frames_available(&b) == SLICE_FRAMES);
        assert(afxdp_frames_available(&a) == 0);
        assert(AFXDP_COUNTER_LOAD(&a.stats, wrong_slice_returns) == 0);

        /* An NF dropping the frame's mbuf (rte_pktmbuf_free in the NF
         * process) returns it straight to its pool; the allocator accepts
         * the frame again (DPDK_OWNED -> ALLOCATED). */
        assert(afxdp_frame_transition(&a, frames[1], AFXDP_FRAME_ALLOCATED,
                                      AFXDP_FRAME_DPDK_OWNED));
        m = afxdp_frame_mbuf(&a, frames[1]);
        rte_pktmbuf_reset(m);
        m->data_off = XDP_PACKET_HEADROOM;
        m->data_len = m->pkt_len = 64;
        rte_pktmbuf_free(m);
        assert(afxdp_frames_available(&a) == 1);
        assert(afxdp_alloc_umem_frame(&a) == frames[1]);
        assert(AFXDP_COUNTER_LOAD(&a.stats, illegal_frame_transitions) == 0);

        /* Duplicate and foreign returns are still rejected. */
        afxdp_free_umem_frame(&a, frames[2]);
        afxdp_free_umem_frame(&a, frames[2]);
        assert(AFXDP_COUNTER_LOAD(&a.stats, duplicate_frame_returns) == 1);
        afxdp_free_umem_frame(&a, (uint64_t)(2 * SLICE_FRAMES) *
                                          AFXDP_FRAME_SIZE);
        assert(AFXDP_COUNTER_LOAD(&a.stats, wrong_slice_returns) == 1);

        for (unsigned i = 0; i < SLICE_FRAMES; i++)
                if (i != 2)
                        afxdp_free_umem_frame(&a, frames[i]);
        assert(afxdp_frames_available(&a) == SLICE_FRAMES);
        assert(afxdp_frames_available(&b) == SLICE_FRAMES);
        for (struct afxdp_socket_info *x = &a; x; x = x == &a ? &b : NULL) {
                rte_mempool_free(x->frame_pool);
                free(x->frame_mbuf);
                free(x->frame_validation);
        }
        rte_free(umem);
}

int
main(int argc, char **argv) {
        int eal_args;

        eal_args = rte_eal_init(argc, argv);
        assert(eal_args >= 0);

        test_zero_copy_allocator();

        /* Legacy ring allocator (native-only mode): negative paths and legal
         * ownership transitions. */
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

        assert(rte_eal_cleanup() == 0);
        puts("combined frame allocator tests (zero copy and ring): PASS");
        return 0;
}
