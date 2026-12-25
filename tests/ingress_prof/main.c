/* SPDX-License-Identifier: BSD-3-Clause */
/* Unit test of the -DAFXDP_PROFILE_INGRESS datapath hooks against fake
 * xsk rings (no kernel, no DPDK). Built by scripts/test_afxdp_units.sh. */
#include <assert.h>
#include <stdio.h>
#include <string.h>

#ifndef AFXDP_PROFILE_INGRESS
#error "build this test with -DAFXDP_PROFILE_INGRESS"
#endif

#include "onvm_afxdp_types.h"

#define RING 8

static void
test_helpers(void) {
        assert(afxdp_ingress_log2_bin(0) == 0);
        assert(afxdp_ingress_log2_bin(1) == 1);
        assert(afxdp_ingress_log2_bin(2) == 2);
        assert(afxdp_ingress_log2_bin(3) == 2);
        assert(afxdp_ingress_log2_bin(4) == 3);
        assert(afxdp_ingress_log2_bin(1023) == 10);
        assert(afxdp_ingress_log2_bin(1024) == 11);
        assert(afxdp_ingress_log2_bin(UINT64_MAX) == 63);
        assert(afxdp_ingress_batch_bin(0) == 0);
        assert(afxdp_ingress_batch_bin(256) == 256);
        assert(afxdp_ingress_batch_bin(257) == 257);
        assert(afxdp_ingress_batch_bin(100000) == 257);
        /* stamps are never zero and ages survive a 32-bit wrap */
        assert(afxdp_ingress_stamp_of(0) != 0);
        {
                uint64_t t0 = ((uint64_t)UINT32_MAX << AFXDP_INGRESS_STAMP_SHIFT)
                              - 64;
                uint32_t s = afxdp_ingress_stamp_of(t0);
                uint64_t age = afxdp_ingress_stamp_age(s, t0 + 4096);
                assert(age >= 4096 - 32 && age <= 4096 + 32);
        }
        assert(afxdp_ingress_frame_sampled(0));
        assert(!afxdp_ingress_frame_sampled(1));
        assert(afxdp_ingress_frame_sampled(1u << AFXDP_INGRESS_RESIDENCE_SHIFT));
}

static void
test_rx_and_return(void) {
        static uint32_t stamps[AFXDP_NUM_FRAMES];
        static struct afxdp_ingress_sock prof;
        static struct afxdp_socket_info xsk;
        struct xdp_desc descs[RING];
        uint32_t prod = 0, cons = 0;
        uint32_t step = 1u << AFXDP_INGRESS_RESIDENCE_SHIFT;
        uint64_t now = 0;

        memset(&prof, 0, sizeof(prof));
        memset(stamps, 0, sizeof(stamps));
        prof.stamp = stamps;
        prof.frame_limit = AFXDP_NUM_FRAMES;
        xsk.iprof = &prof;
        xsk.rx.ring = descs;
        xsk.rx.mask = RING - 1;
        xsk.rx.size = RING;
        xsk.rx.producer = &prod;
        xsk.rx.consumer = &cons;
        /* frames: 0 (sampled), 1, step (sampled), step+1; with headroom */
        descs[0].addr = 0 * AFXDP_FRAME_SIZE + 256;
        descs[1].addr = 1 * AFXDP_FRAME_SIZE + 256;
        descs[2].addr = (uint64_t)step * AFXDP_FRAME_SIZE + 256;
        descs[3].addr = (uint64_t)(step + 1) * AFXDP_FRAME_SIZE + 256;
        afxdp_ingress_rx(&xsk, 0, 4, 4);
        assert(prof.ring[AFXDP_INGRESS_RX].polls == 1);
        assert(prof.ring[AFXDP_INGRESS_RX].batches == 1);
        assert(prof.ring[AFXDP_INGRESS_RX].entries == 4);
        assert(prof.ring[AFXDP_INGRESS_RX].limited == 1); /* got == budget */
        assert(prof.ring[AFXDP_INGRESS_RX].hist[4] == 1);
        assert(prof.res.stamped == 2);
        assert(stamps[0] && !stamps[1] && stamps[step] && !stamps[step + 1]);
        /* empty poll: counted, not a batch */
        afxdp_ingress_rx(&xsk, 0, 0, 4);
        assert(prof.ring[AFXDP_INGRESS_RX].polls == 2);
        assert(prof.ring[AFXDP_INGRESS_RX].batches == 1);
        assert(prof.ring[AFXDP_INGRESS_RX].hist[0] == 0);
        /* frame 0 goes home; frame step is received again first */
        afxdp_ingress_return(&xsk, 0, &now);
        assert(now != 0);
        assert(prof.res.returned == 1 && stamps[0] == 0);
        afxdp_ingress_return(&xsk, 0, &now);   /* duplicate: ignored */
        afxdp_ingress_return(&xsk, 1, &now);   /* unsampled: ignored */
        assert(prof.res.returned == 1);
        afxdp_ingress_rx(&xsk, 2, 1, 4);       /* descs[2] = frame step */
        assert(prof.res.overwritten == 1 && prof.res.stamped == 3);
        {
                uint64_t total = 0;
                for (unsigned b = 0; b < AFXDP_INGRESS_LOG2_BINS; b++)
                        total += prof.res.hist[b];
                assert(total == 1);
        }
        /* uninstrumented socket: hooks do nothing */
        xsk.iprof = NULL;
        afxdp_ingress_rx(&xsk, 0, 4, 4);
        afxdp_ingress_return(&xsk, step, &now);
        assert(prof.ring[AFXDP_INGRESS_RX].polls == 3);
}

static void
test_refill(void) {
        static struct afxdp_ingress_sock prof;
        static struct afxdp_socket_info xsk;
        static struct xsk_ring_prod fq;
        uint64_t fill[RING];
        uint32_t prod = 0, cons = 0;

        memset(&prof, 0, sizeof(prof));
        xsk.iprof = &prof;
        fq.ring = fill;
        fq.mask = RING - 1;
        fq.size = RING;
        fq.producer = &prod;
        fq.consumer = &cons;
        fq.cached_prod = 0;
        fq.cached_cons = RING;          /* libxdp keeps cons + size cached */

        xsk.fill_refill_debt = 0;
        afxdp_ingress_debt_add(&xsk, 4);       /* opens an episode */
        assert(prof.refill.debt_open_tsc != 0);
        assert(prof.refill.debt_level_hist[afxdp_ingress_log2_bin(4)] == 1);
        xsk.fill_refill_debt = 4;
        /* full repayment closes the episode */
        xsk.fill_refill_debt = 0;
        afxdp_ingress_refill(&xsk, &fq, 4, 4, 100);
        assert(prof.refill.calls == 1 && prof.refill.posted == 4);
        assert(prof.refill.debt_episodes == 1);
        assert(prof.refill.debt_open_tsc == 0);
        assert(prof.ring[AFXDP_INGRESS_FILL].limited == 0);
        assert(prof.ring[AFXDP_INGRESS_FILL].hist[4] == 1);
        /* pool short: room is there, pool had 2 */
        xsk.fill_refill_debt = 4;
        afxdp_ingress_refill(&xsk, &fq, 4, 2, 2);
        assert(prof.refill.short_pool == 1);
        assert(prof.ring[AFXDP_INGRESS_FILL].limited == 1);
        /* unknown pool count (Port 1) + zero frames: pool short */
        afxdp_ingress_refill(&xsk, &fq, 4, 0, UINT32_MAX);
        assert(prof.refill.short_pool == 2);
        /* reserve failure with room and frames: other */
        afxdp_ingress_refill(&xsk, &fq, 4, 0, 100);
        assert(prof.refill.short_other == 1);
        /* ring full: producer RING ahead of consumer */
        prod = RING;
        fq.cached_prod = RING;
        fq.cached_cons = RING;          /* stale: forces a re-read */
        afxdp_ingress_refill(&xsk, &fq, 4, 0, 100);
        assert(prof.refill.short_ring == 1);
        assert(prof.refill.calls == 5);
        assert(prof.refill.requested == 20);
}

static void
test_tx_cq(void) {
        static struct afxdp_ingress_sock prof;
        static struct afxdp_socket_info xsk;

        memset(&prof, 0, sizeof(prof));
        xsk.iprof = &prof;
        afxdp_ingress_ring_batch(&xsk, AFXDP_INGRESS_TX, 3, 5); /* short */
        afxdp_ingress_ring_batch(&xsk, AFXDP_INGRESS_TX, 5, 5);
        assert(prof.ring[AFXDP_INGRESS_TX].limited == 1);
        assert(prof.ring[AFXDP_INGRESS_TX].entries == 8);
        afxdp_ingress_ring_batch(&xsk, AFXDP_INGRESS_CQ, 256, 256); /* full */
        afxdp_ingress_ring_batch(&xsk, AFXDP_INGRESS_CQ, 0, 256);
        assert(prof.ring[AFXDP_INGRESS_CQ].limited == 1);
        assert(prof.ring[AFXDP_INGRESS_CQ].polls == 2);
        assert(prof.ring[AFXDP_INGRESS_CQ].batches == 1);
        assert(prof.ring[AFXDP_INGRESS_CQ].hist[256] == 1);
}

int
main(void) {
        test_helpers();
        test_rx_and_return();
        test_refill();
        test_tx_cq();
        puts("ingress profile hook tests: PASS");
        return 0;
}
