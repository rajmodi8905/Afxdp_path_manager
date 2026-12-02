/*
 * Stand-in for an ONVM NF: a separate binary started as a DPDK secondary
 * process, exactly like simple_forward/bridge are. It only uses stock DPDK
 * mbuf APIs (no knowledge of UMEM beyond looking up the shared memzone for
 * verification), so whatever works here works for a stock NF with the same
 * API usage.
 *
 * For every mbuf: check it is a pinned-extbuf mbuf of one of the two frame
 * pools, that it points at the frame the manager says it does, that the
 * manager's in-place stamp is there, then mutate one word in place and
 * forward it (or free it, to exercise NF-side free returning the frame).
 *
 * nf_mode 1/2 are the clone experiments (see zc_mech.c).
 */
#include <signal.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <rte_eal.h>
#include <rte_lcore.h>
#include <rte_errno.h>
#include <rte_cycles.h>
#include "zc_common.h"

#define BURST 32

static void flush_caches(struct rte_mempool *pa, struct rte_mempool *pb) {
        unsigned l = rte_lcore_id();
        if (l == LCORE_ID_ANY) return;
        rte_mempool_cache_flush(rte_mempool_default_cache(pa, l), pa);
        rte_mempool_cache_flush(rte_mempool_default_cache(pb, l), pb);
}

int main(int argc, char **argv) {
        const struct rte_memzone *mz, *um;
        struct zc_shared *s;
        struct rte_mempool *pa, *pb, *clone_pool = NULL;
        struct rte_ring *in, *out_tx1, *out_o2a;
        struct rte_mbuf *pkts[BURST], *o1[BURST], *o2[BURST];
        struct zc_proc_stats *st;

        if (rte_eal_init(argc, argv) < 0 || rte_eal_process_type() != RTE_PROC_SECONDARY) {
                fprintf(stderr, "zc_nf: must run as a DPDK secondary\n");
                return 2;
        }
        mz = rte_memzone_lookup(ZC_MZ_SHARED);
        um = rte_memzone_lookup(ZC_MZ_UMEM);
        pa = rte_mempool_lookup(ZC_POOL_A);
        pb = rte_mempool_lookup(ZC_POOL_B);
        in = rte_ring_lookup(ZC_RING_TO_NF);
        out_tx1 = rte_ring_lookup(ZC_RING_OUT_TX1);
        out_o2a = rte_ring_lookup(ZC_RING_OUT_O2A);
        if (!mz || !um || !pa || !pb || !in || !out_tx1 || !out_o2a) {
                fprintf(stderr, "zc_nf: lookup failed\n");
                return 2;
        }
        s = mz->addr;
        st = &s->nf;
        zc_who = "nf";
        if ((uintptr_t)um->addr != s->umem_va) {
                fprintf(stderr, "zc_nf: UMEM VA differs in this process: %p vs 0x%lx\n", um->addr,
                        (unsigned long)s->umem_va);
                return 3;
        }
        if (s->nf_mode) {
                clone_pool = rte_pktmbuf_pool_create("zc_nf_clones", 1023, 0, 0, 0, rte_socket_id());
                if (!clone_pool) {
                        fprintf(stderr, "zc_nf: clone pool: %s\n", rte_strerror(rte_errno));
                        return 2;
                }
        }
        printf("zc_nf: pid %d lcore %u, UMEM VA %p identical to primary, mode %u, drop_ppm %u\n", getpid(),
               rte_lcore_id(), um->addr, s->nf_mode, s->drop_ppm);
        fflush(stdout);
        s->nf_ready = 1;

        while (!s->stop) {
                unsigned n = rte_ring_dequeue_burst(in, (void **)pkts, BURST, NULL), n1 = 0, n2 = 0;
                for (unsigned i = 0; i < n; i++) {
                        struct rte_mbuf *m = pkts[i];
                        int g = zc_guard(s, m, pa, pb);
                        uint32_t f;
                        uint8_t *p;
                        struct zc_stamp *sp;

                        st->seen++;
                        if (g) {
                                st->bad_shape++;
                                if (g == G_TABLE) st->bad_table++;
                                if (g == G_POOL) st->bad_pool++;
                                if (g == G_ADDR) st->bad_addr++;
                                if (g == G_NOT_PINNED) st->bad_flags++;
                                continue; /* never touch it again; the audit will find it */
                        }
                        f = zc_frame_of_mbuf(s, m);
                        if (s->state[f] != S_NF) st->bad_state++;
                        p = rte_pktmbuf_mtod(m, uint8_t *);
                        if ((uintptr_t)p != s->umem_va + (uint64_t)f * ZC_FSZ + m->data_off) st->bad_addr++;
                        sp = (struct zc_stamp *)(p + ZC_STAMP_OFF);
                        if (m->data_len < ZC_MARK_OFF + 4 || sp->magic != ZC_MAGIC || sp->frame != f) {
                                st->bad_stamp++;
                        }
                        *(uint32_t *)(p + ZC_MARK_OFF) = zc_nf_mark(f); /* in-place mutation */
                        st->mutated++;

                        if (s->nf_mode == 1 || s->nf_mode == 2) {
                                struct rte_mbuf *c = rte_pktmbuf_clone(m, clone_pool);
                                if (!c) { st->ring_full++; }
                                else if (s->nf_mode == 1) {
                                        rte_pktmbuf_free(c); /* clone dies first: refcount back to 1 */
                                } else {
                                        /* clone outlives the original: the original's free is deferred,
                                         * and the clone's free calls shinfo->free_cb, a function pointer
                                         * that was written by the primary process. */
                                        zc_trans(s, f, S_NF, S_FREE);
                                        rte_pktmbuf_free(m);
                                        printf("zc_nf: mode 2: original freed, shinfo refcnt now %u; calling "
                                               "free on the clone (free_cb=%p)\n",
                                               rte_mbuf_ext_refcnt_read(c->shinfo), (void *)c->shinfo->free_cb);
                                        fflush(stdout);
                                        rte_pktmbuf_free(c);
                                        printf("zc_nf: mode 2: clone free returned\n");
                                        fflush(stdout);
                                        st->dropped++;
                                        continue;
                                }
                        }
                        if (s->nf_work_cycles) {
                                uint64_t until = rte_rdtsc() + s->nf_work_cycles;
                                while (rte_rdtsc() < until) rte_pause();
                        }
                        if (s->drop_ppm && (sp->seq * 2654435761u) % 1000000u < s->drop_ppm) {
                                zc_trans(s, f, S_NF, S_FREE);
                                rte_pktmbuf_free(m); /* NF drop: frame must go back to its home pool */
                                st->dropped++;
                                continue;
                        }
                        if ((m->udata64 & 0xff) == ZC_R_O2A) o2[n2++] = m;
                        else o1[n1++] = m;
                }
                if (n1) {
                        unsigned k = rte_ring_enqueue_burst(out_tx1, (void **)o1, n1, NULL);
                        st->returned += k;
                        for (; k < n1; k++) {
                                zc_trans(s, zc_frame_of_mbuf(s, o1[k]), S_NF, S_FREE);
                                rte_pktmbuf_free(o1[k]);
                                st->ring_full++;
                        }
                }
                if (n2) {
                        unsigned k = rte_ring_enqueue_burst(out_o2a, (void **)o2, n2, NULL);
                        st->returned += k;
                        for (; k < n2; k++) {
                                zc_trans(s, zc_frame_of_mbuf(s, o2[k]), S_NF, S_FREE);
                                rte_pktmbuf_free(o2[k]);
                                st->ring_full++;
                        }
                }
        }
        flush_caches(pa, pb);
        if (clone_pool) rte_mempool_free(clone_pool);
        printf("zc_nf: exit seen=%lu mutated=%lu dropped=%lu returned=%lu ring_full=%lu bad_shape=%lu bad_state=%lu "
               "bad_stamp=%lu bad_addr=%lu\n",
               (unsigned long)st->seen, (unsigned long)st->mutated, (unsigned long)st->dropped,
               (unsigned long)st->returned, (unsigned long)st->ring_full, (unsigned long)st->bad_shape,
               (unsigned long)st->bad_state, (unsigned long)st->bad_stamp, (unsigned long)st->bad_addr);
        return 0;
}
