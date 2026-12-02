/*
 * E1 + E5a: mechanism experiments at full production scale, no NIC.
 *
 *   setup   256 MiB UMEM memzone, two 32768-mbuf pinned-extbuf pools,
 *           frame<->mbuf bijection, per-slice pool ownership
 *   guards  every unsupported mbuf shape is detected by the boundary guard;
 *           in-frame prepend/adj/append stay zero-copy
 *   stress  producer (lcore A) -> NF secondary process (lcore C) -> consumer
 *           (lcore B, frees frames it did not allocate), mempool caches on,
 *           NF drops a fraction (NF-side free), global ownership table,
 *           exact conservation and full drain audit at the end
 *   clone1  NF clones then frees the clone first (expected safe)
 *   clone2  NF frees the original first, clone last (expected unsafe:
 *           free_cb pointer from the primary is called in the NF)
 *
 * Usage: zc_mech <EAL args> -- <setup|guards|stress|clone1|clone2> [secs] [drop_ppm]
 */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <libgen.h>
#include <signal.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/wait.h>
#include <rte_cycles.h>
#include <rte_eal.h>
#include <rte_errno.h>
#include <rte_launch.h>
#include <rte_lcore.h>
#include "zc_common.h"

#define BURST 32
#define POOL_CACHE 256
#define PLEN 60u

static struct zc_shared *S;
static struct rte_mempool *PA, *PB;
static struct rte_ring *TO_NF, *OUT1, *OUT2;
static int fails;
static volatile int prod_stop, cons_stop;
static uint64_t produced, consumed, cons_bad_mark, cons_bad_guard, prod_ring_full;
static char nf_path[512], file_prefix[64] = "zcproof";

#define CHECK(c, ...) do { int c_ = (c); printf("  %s ", c_ ? "ok  " : "FAIL"); printf(__VA_ARGS__); \
                           printf("\n"); if (!c_) fails++; } while (0)

struct iter { uint32_t seen[ZC_NFR]; unsigned bad; struct rte_mempool *mp; };
static void iter_cb(struct rte_mempool *mp, void *arg, void *obj, unsigned idx) {
        struct iter *it = arg;
        struct rte_mbuf *m = obj;
        uintptr_t off = (uintptr_t)m->buf_addr - S->umem_va;
        uint32_t f = (uint32_t)(off / ZC_FSZ);
        (void)idx;
        if (off % ZC_FSZ || f >= ZC_NFR) { it->bad++; return; }
        if ((mp == PA) != (f < ZC_HALF)) it->bad++; /* frame must live in its pool's slice */
        if (it->seen[f]++) it->bad++;
        S->frame_mbuf[f] = m;
}

static int setup(void) {
        const struct rte_memzone *um, *sz;
        struct rte_pktmbuf_extmem ea, eb;
        static struct iter it;
        int sock = (int)rte_socket_id();
        uint64_t t0 = rte_get_timer_cycles();

        um = rte_memzone_reserve_aligned(ZC_MZ_UMEM, (size_t)ZC_NFR * ZC_FSZ, sock, RTE_MEMZONE_2MB, 2u << 20);
        sz = rte_memzone_reserve(ZC_MZ_SHARED, sizeof(struct zc_shared), sock, 0);
        if (!um || !sz) { printf("memzone: %s\n", rte_strerror(rte_errno)); return -1; }
        S = sz->addr;
        memset(S, 0, sizeof(*S));
        S->umem_va = (uintptr_t)um->addr;
        S->umem_len = um->len;
        memset(um->addr, 0, um->len);
        printf("UMEM memzone %p len %zu MiB socket %d hugepage %lu KiB\n", um->addr, um->len >> 20,
               um->socket_id, (unsigned long)um->hugepage_sz >> 10);
        CHECK(um->len >= (size_t)ZC_NFR * ZC_FSZ && um->socket_id == sock, "UMEM is %u frames x %u B on socket %d",
              ZC_NFR, ZC_FSZ, sock);

        ea = (struct rte_pktmbuf_extmem){ .buf_ptr = um->addr, .buf_iova = RTE_BAD_IOVA,
                                          .buf_len = (size_t)ZC_HALF * ZC_FSZ, .elt_size = ZC_FSZ };
        eb = ea;
        eb.buf_ptr = (uint8_t *)um->addr + (size_t)ZC_HALF * ZC_FSZ;
        PA = rte_pktmbuf_pool_create_extbuf(ZC_POOL_A, ZC_HALF, POOL_CACHE, 0, ZC_FSZ, sock, &ea, 1);
        PB = rte_pktmbuf_pool_create_extbuf(ZC_POOL_B, ZC_HALF, POOL_CACHE, 0, ZC_FSZ, sock, &eb, 1);
        if (!PA || !PB) { printf("pool: %s\n", rte_strerror(rte_errno)); return -1; }
        CHECK(rte_mempool_avail_count(PA) == ZC_HALF && rte_mempool_avail_count(PB) == ZC_HALF,
              "two pinned-extbuf pools of %u mbufs (header pool memory %zu KiB each)", ZC_HALF,
              (size_t)PA->size * (PA->header_size + PA->elt_size + PA->trailer_size) >> 10);

        it.bad = 0; it.mp = PA;
        rte_mempool_obj_iter(PA, iter_cb, &it);
        rte_mempool_obj_iter(PB, iter_cb, &it);
        for (uint32_t f = 0; f < ZC_NFR; f++) if (it.seen[f] != 1) it.bad++;
        CHECK(it.bad == 0, "frame<->mbuf bijection over all %u frames, each mbuf in its slice's pool (bad=%u)",
              ZC_NFR, it.bad);
        TO_NF = rte_ring_create(ZC_RING_TO_NF, ZC_RING_SIZE, sock, 0);
        OUT1 = rte_ring_create(ZC_RING_OUT_TX1, ZC_RING_SIZE, sock, 0);
        OUT2 = rte_ring_create(ZC_RING_OUT_O2A, ZC_RING_SIZE, sock, 0);
        if (!TO_NF || !OUT1 || !OUT2) return -1;
        printf("setup took %.2f s\n", (double)(rte_get_timer_cycles() - t0) / rte_get_timer_hz());
        return 0;
}

/* ---------------- guards (E5a) ---------------- */
static void prep(struct rte_mbuf *m, uint32_t f, uint32_t seq) {
        uint8_t *p;
        struct zc_stamp *sp;
        m->data_off = ZC_HEADROOM;
        m->data_len = m->pkt_len = PLEN;
        m->nb_segs = 1;
        m->next = NULL;
        p = rte_pktmbuf_mtod(m, uint8_t *);
        sp = (struct zc_stamp *)(p + ZC_STAMP_OFF);
        sp->magic = ZC_MAGIC; sp->frame = f; sp->seq = seq;
}

static void guards(void) {
        struct rte_mempool *stock = rte_pktmbuf_pool_create("zc_stock", 63, 0, 0, RTE_MBUF_DEFAULT_BUF_SIZE,
                                                            rte_socket_id());
        struct rte_mempool *ind = rte_pktmbuf_pool_create("zc_ind", 63, 0, 0, 0, rte_socket_id());
        struct rte_mbuf *a = rte_pktmbuf_alloc(PA), *b = rte_pktmbuf_alloc(PB), *c, *x;
        uint32_t fa, fb;
        uint8_t *p0;
        int g;

        printf("== guards ==\n");
        if (!stock || !ind || !a || !b) { CHECK(0, "guard setup"); return; }
        fa = zc_frame_of_mbuf(S, a); fb = zc_frame_of_mbuf(S, b);
        prep(a, fa, 1); prep(b, fb, 2);
        CHECK(zc_guard(S, a, PA, PB) == G_OK && zc_guard(S, b, PA, PB) == G_OK,
              "fresh single-segment pinned mbufs pass (frame %u in A, %u in B)", fa, fb);
        CHECK(fa < ZC_HALF && fb >= ZC_HALF, "pool A hands out Slice-A frames, pool B Slice-B frames");

        /* In-frame header edits stay zero-copy: same frame, pointer moves inside it. */
        p0 = rte_pktmbuf_mtod(a, uint8_t *);
        {
                char *np = rte_pktmbuf_prepend(a, 14);
                CHECK(np && (uint8_t *)np == p0 - 14 && zc_guard(S, a, PA, PB) == G_OK,
                      "prepend 14 B (encap) stays inside the frame, guard still ok");
        }
        rte_pktmbuf_adj(a, 14);
        CHECK(rte_pktmbuf_mtod(a, uint8_t *) == p0 && rte_pktmbuf_append(a, 64) && zc_guard(S, a, PA, PB) == G_OK,
              "adj + append 64 B stay inside the frame, guard still ok");
        rte_pktmbuf_trim(a, 64);
        CHECK(rte_pktmbuf_prepend(a, ZC_HEADROOM + 1) == NULL,
              "prepend beyond the 256 B headroom fails cleanly (no silent reallocation/copy)");

        /* Unsupported shapes: each must be refused at the boundary. */
        rte_mbuf_refcnt_update(a, 1);
        g = zc_guard(S, a, PA, PB);
        CHECK(g == G_REFCNT, "refcnt 2 (rte_mbuf_refcnt_update) rejected: %s", zc_guard_name[g]);
        rte_mbuf_refcnt_update(a, -1);

        c = rte_pktmbuf_clone(a, ind);
        g = zc_guard(S, a, PA, PB);
        CHECK(c && g == G_NOT_PINNED, "original of a clone rejected while clone alive: %s (ext refcnt %u)",
              zc_guard_name[g], rte_mbuf_ext_refcnt_read(a->shinfo));
        g = c ? zc_guard(S, c, PA, PB) : -1;
        CHECK(c && g != G_OK, "the clone itself rejected: %s (clone buf_addr == frame: %s)",
              g >= 0 ? zc_guard_name[g] : "-", c && c->buf_addr == a->buf_addr ? "yes" : "no");
        rte_pktmbuf_free(c);
        CHECK(zc_guard(S, a, PA, PB) == G_OK && rte_mbuf_ext_refcnt_read(a->shinfo) == 1,
              "after the clone is freed the original passes again");

        x = rte_pktmbuf_alloc(PA);
        prep(x, zc_frame_of_mbuf(S, x), 3);
        CHECK(rte_pktmbuf_chain(a, x) == 0 && (g = zc_guard(S, a, PA, PB)) == G_SEGS,
              "two-segment chain rejected: %s", zc_guard_name[g]);
        a->next = NULL; a->nb_segs = 1; a->pkt_len = a->data_len;
        rte_pktmbuf_free(x);

        x = rte_pktmbuf_alloc(stock);
        g = zc_guard(S, x, PA, PB);
        CHECK(x && g == G_NOT_PINNED, "ordinary (non-UMEM) mbuf rejected: %s", zc_guard_name[g]);
        rte_pktmbuf_free(x);

        a->data_len = (uint16_t)(ZC_FSZ - ZC_HEADROOM + 1); a->pkt_len = a->data_len;
        g = zc_guard(S, a, PA, PB);
        CHECK(g == G_BOUNDS, "data running past the 4 KiB frame rejected: %s", zc_guard_name[g]);
        a->data_len = PLEN; a->pkt_len = PLEN + 1;
        g = zc_guard(S, a, PA, PB);
        CHECK(g == G_LEN, "data_len != pkt_len rejected: %s", zc_guard_name[g]);
        a->pkt_len = PLEN;
        a->data_len = (uint16_t)(ZC_FSZ - ZC_HEADROOM); a->pkt_len = a->data_len;
        CHECK(zc_guard(S, a, PA, PB) == G_OK, "largest packet that fits a frame (%u B) passes",
              ZC_FSZ - ZC_HEADROOM);
        rte_pktmbuf_free(a);
        rte_pktmbuf_free(b);
        CHECK(rte_mempool_avail_count(PA) == ZC_HALF && rte_mempool_avail_count(PB) == ZC_HALF,
              "pools whole again after guard tests");
        rte_mempool_free(stock);
        rte_mempool_free(ind);
}

/* ---------------- stress (E1) ---------------- */
static int producer(void *arg) {
        uint32_t seq = 0;
        unsigned turn = 0;
        (void)arg;
        while (!prod_stop) {
                struct rte_mbuf *m[BURST];
                struct rte_mempool *mp = (turn++ & 1) ? PB : PA;
                unsigned k;
                if (rte_pktmbuf_alloc_bulk(mp, m, BURST) != 0) continue;
                for (unsigned i = 0; i < BURST; i++) {
                        uint32_t f = zc_frame_of_mbuf(S, m[i]);
                        zc_trans(S, f, S_FREE, S_NF);
                        prep(m[i], f, seq++);
                        m[i]->udata64 = ZC_R_TX1;
                }
                k = rte_ring_enqueue_burst(TO_NF, (void **)m, BURST, NULL);
                produced += k;
                for (unsigned i = k; i < BURST; i++) {
                        zc_trans(S, zc_frame_of_mbuf(S, m[i]), S_NF, S_FREE);
                        rte_pktmbuf_free(m[i]);
                        prod_ring_full++;
                }
        }
        rte_mempool_cache_flush(rte_mempool_default_cache(PA, rte_lcore_id()), PA);
        rte_mempool_cache_flush(rte_mempool_default_cache(PB, rte_lcore_id()), PB);
        return 0;
}

static int consumer(void *arg) {
        (void)arg;
        for (;;) {
                struct rte_mbuf *m[BURST];
                unsigned n = rte_ring_dequeue_burst(OUT1, (void **)m, BURST, NULL);
                if (!n && cons_stop) break;
                for (unsigned i = 0; i < n; i++) {
                        uint32_t f = zc_frame_of_mbuf(S, m[i]);
                        uint8_t *p = rte_pktmbuf_mtod(m[i], uint8_t *);
                        if (zc_guard(S, m[i], PA, PB) != G_OK) cons_bad_guard++;
                        if (*(uint32_t *)(p + ZC_MARK_OFF) != zc_nf_mark(f)) cons_bad_mark++;
                        zc_trans(S, f, S_NF, S_FREE);
                }
                if (n) rte_pktmbuf_free_bulk(m, n); /* frees frames of both pools, allocated on another lcore */
                consumed += n;
        }
        rte_mempool_cache_flush(rte_mempool_default_cache(PA, rte_lcore_id()), PA);
        rte_mempool_cache_flush(rte_mempool_default_cache(PB, rte_lcore_id()), PB);
        return 0;
}

static pid_t start_nf(unsigned lcore) {
        char l[8];
        char pref[80];
        pid_t pid;
        snprintf(l, sizeof l, "%u", lcore);
        snprintf(pref, sizeof pref, "--file-prefix=%s", file_prefix);
        S->nf_ready = 0;
        S->stop = 0;
        pid = fork();
        if (pid == 0) {
                char *args[] = { nf_path, "-l", l, "--proc-type=secondary", pref, "--no-pci", "--log-level=4", NULL };
                execv(nf_path, args);
                _exit(127);
        }
        for (int i = 0; i < 1000 && !S->nf_ready; i++) {
                int st;
                if (waitpid(pid, &st, WNOHANG) == pid) { printf("NF exited early 0x%x\n", st); return -1; }
                rte_delay_ms(10);
        }
        return S->nf_ready ? pid : -1;
}

static int stop_nf(pid_t pid, int *status) {
        S->stop = 1;
        for (int i = 0; i < 500; i++) {
                if (waitpid(pid, status, WNOHANG) == pid) return 0;
                rte_delay_ms(10);
        }
        kill(pid, SIGKILL);
        waitpid(pid, status, 0);
        return -1;
}

/* Quiescent audit: every frame FREE, both pools full, and a full drain sees each frame exactly once. */
static void audit(const char *tag) {
        static struct rte_mbuf *all[ZC_HALF];
        static uint8_t seen[ZC_NFR];
        unsigned cnt[S_MAX] = { 0 }, n, dup = 0, wrong = 0, missing = 0;
        memset(seen, 0, sizeof seen);
        for (uint32_t f = 0; f < ZC_NFR; f++) cnt[S->state[f] < S_MAX ? S->state[f] : 0]++;
        CHECK(cnt[S_FREE] == ZC_NFR, "%s: ownership table all FREE (%u FREE, %u NF, %u other)", tag, cnt[S_FREE],
              cnt[S_NF], ZC_NFR - cnt[S_FREE] - cnt[S_NF]);
        CHECK(rte_mempool_avail_count(PA) == ZC_HALF && rte_mempool_avail_count(PB) == ZC_HALF,
              "%s: per-slice conservation: pool A %u/%u, pool B %u/%u available", tag,
              rte_mempool_avail_count(PA), ZC_HALF, rte_mempool_avail_count(PB), ZC_HALF);
        for (int p = 0; p < 2; p++) {
                struct rte_mempool *mp = p ? PB : PA;
                rte_mempool_cache_flush(rte_mempool_default_cache(mp, rte_lcore_id()), mp);
                for (n = 0; n < ZC_HALF && rte_mempool_get(mp, (void **)&all[n]) == 0; n++) {
                        uint32_t f = zc_frame_of_mbuf(S, all[n]);
                        if (f >= ZC_NFR || (f < ZC_HALF) != (p == 0)) { wrong++; continue; }
                        if (seen[f]++) dup++;
                        if (S->frame_mbuf[f] != all[n] || !RTE_MBUF_HAS_PINNED_EXTBUF(all[n])) wrong++;
                }
                rte_mempool_put_bulk(mp, (void **)all, n);
        }
        for (uint32_t f = 0; f < ZC_NFR; f++) if (!seen[f]) missing++;
        CHECK(!dup && !wrong && !missing, "%s: full drain saw every frame exactly once in its home pool "
              "(missing=%u duplicate=%u wrong=%u)", tag, missing, dup, wrong);
        CHECK(rte_atomic64_read(&S->violations) == 0, "%s: zero illegal ownership transitions (%ld)%s%s", tag,
              (long)rte_atomic64_read(&S->violations), rte_atomic64_read(&S->violations) ? ": first: " : "",
              S->first_violation);
}

static void stress(unsigned secs, uint32_t drop_ppm) {
        pid_t pid;
        int st = 0;
        unsigned lc_prod = rte_get_next_lcore(-1, 1, 0), lc_cons = rte_get_next_lcore(lc_prod, 1, 0);
        uint64_t t0, hz = rte_get_timer_hz();
        double el;
        printf("== stress %u s, NF drop %u ppm, pool cache %u ==\n", secs, drop_ppm, POOL_CACHE);
        if (lc_prod >= RTE_MAX_LCORE || lc_cons >= RTE_MAX_LCORE) { CHECK(0, "need 3 lcores (-l a,b,c)"); return; }
        S->drop_ppm = drop_ppm; S->nf_mode = 0;
        memset(&S->nf, 0, sizeof S->nf);
        pid = start_nf(31);
        if (pid < 0) { CHECK(0, "NF start"); return; }
        printf("  main lcore %u monitors; producer lcore %u, consumer lcore %u, NF process lcore 31\n",
               rte_lcore_id(), lc_prod, lc_cons);
        prod_stop = cons_stop = 0;
        rte_eal_remote_launch(consumer, NULL, lc_cons);
        rte_eal_remote_launch(producer, NULL, lc_prod);
        t0 = rte_get_timer_cycles();
        for (unsigned s = 1; s <= secs; s++) {
                while (rte_get_timer_cycles() - t0 < s * hz) rte_pause();
                if (s % 5 == 0 || s == secs)
                        printf("  t=%2us produced=%lu nf_seen=%lu consumed=%lu nf_dropped=%lu in-flight(A)=%u (B)=%u\n", s,
                               (unsigned long)produced, (unsigned long)S->nf.seen, (unsigned long)consumed,
                               (unsigned long)S->nf.dropped, rte_mempool_in_use_count(PA), rte_mempool_in_use_count(PB));
        }
        prod_stop = 1;
        rte_eal_wait_lcore(lc_prod);
        while (rte_ring_count(TO_NF)) rte_pause();
        rte_delay_ms(50);
        cons_stop = 1;
        rte_eal_wait_lcore(lc_cons);
        stop_nf(pid, &st);
        el = (double)(rte_get_timer_cycles() - t0) / hz;
        printf("  totals: produced %lu, NF seen %lu, NF mutated %lu, NF freed %lu, consumed %lu, ring-full %lu (%.2f M "
               "frame handoffs/s across processes)\n",
               (unsigned long)produced, (unsigned long)S->nf.seen, (unsigned long)S->nf.mutated,
               (unsigned long)S->nf.dropped, (unsigned long)consumed, (unsigned long)(prod_ring_full + S->nf.ring_full),
               produced / el / 1e6);
        CHECK(WIFEXITED(st) && WEXITSTATUS(st) == 0, "NF secondary exited cleanly");
        CHECK(S->nf.seen == produced && S->nf.bad_shape == 0 && S->nf.bad_stamp == 0 && S->nf.bad_state == 0 &&
              S->nf.bad_addr == 0,
              "NF saw every mbuf as a pinned UMEM frame at the expected address with the producer's stamp "
              "(bad shape/stamp/state/addr = %lu/%lu/%lu/%lu)",
              (unsigned long)S->nf.bad_shape, (unsigned long)S->nf.bad_stamp, (unsigned long)S->nf.bad_state,
              (unsigned long)S->nf.bad_addr);
        CHECK(cons_bad_mark == 0 && cons_bad_guard == 0 && consumed + S->nf.dropped + S->nf.ring_full == produced,
              "every NF in-place mutation visible to the primary; accounting closes (bad mark %lu, bad guard %lu)",
              (unsigned long)cons_bad_mark, (unsigned long)cons_bad_guard);
        audit("stress");
}

static void clone_test(unsigned mode) {
        pid_t pid;
        int st = 0;
        unsigned n = 64, got = 0;
        struct rte_mbuf *m[64];
        printf("== clone%u: NF %s ==\n", mode, mode == 1 ? "frees the clone first" : "frees the original first");
        S->drop_ppm = 0; S->nf_mode = mode;
        memset(&S->nf, 0, sizeof S->nf);
        pid = start_nf(31);
        if (pid < 0) { CHECK(0, "NF start"); return; }
        if (rte_pktmbuf_alloc_bulk(PA, m, n)) { CHECK(0, "alloc"); return; }
        for (unsigned i = 0; i < n; i++) {
                uint32_t f = zc_frame_of_mbuf(S, m[i]);
                zc_trans(S, f, S_FREE, S_NF);
                prep(m[i], f, i);
                m[i]->udata64 = ZC_R_TX1;
        }
        rte_ring_enqueue_burst(TO_NF, (void **)m, n, NULL);
        for (int t = 0; t < 200 && S->nf.seen < n; t++) {
                if (waitpid(pid, &st, WNOHANG) == pid) { pid = -1; break; }
                rte_delay_ms(10);
        }
        rte_delay_ms(100);
        if (pid > 0 && waitpid(pid, &st, WNOHANG) == pid) pid = -1;
        if (pid > 0) stop_nf(pid, &st);
        while (rte_ring_count(OUT1)) {
                struct rte_mbuf *r;
                rte_ring_dequeue(OUT1, (void **)&r);
                if (zc_guard(S, r, PA, PB) == G_OK) got++;
                zc_trans(S, zc_frame_of_mbuf(S, r), S_NF, S_FREE);
                rte_pktmbuf_free(r);
        }
        printf("  NF exit: %s %d; NF seen %lu, returned %lu, guard-clean returns %u\n",
               WIFSIGNALED(st) ? "signal" : "status", WIFSIGNALED(st) ? WTERMSIG(st) : WEXITSTATUS(st),
               (unsigned long)S->nf.seen, (unsigned long)S->nf.returned, got);
        if (mode == 1) {
                CHECK(WIFEXITED(st) && WEXITSTATUS(st) == 0 && got == n,
                      "clone freed before the original: NF survives, all %u frames return guard-clean", n);
                audit("clone1");
        } else {
                unsigned leaked = ZC_HALF - rte_mempool_avail_count(PA);
                printf("  RESULT clone2: NF %s, %u Slice-A frames not back in pool A\n",
                       WIFSIGNALED(st) ? "CRASHED" : "survived", leaked);
                CHECK(WIFSIGNALED(st) || leaked > 0,
                      "clone outliving its original is unsafe in an NF process (expected: crash or lost frames)");
        }
}

int main(int argc, char **argv) {
        int r = rte_eal_init(argc, argv);
        const char *what;
        if (r < 0) { fprintf(stderr, "EAL init failed\n"); return 2; }
        argc -= r; argv += r;
        what = argc > 1 ? argv[1] : "setup";
        snprintf(nf_path, sizeof nf_path, "%s", getenv("ZC_NF") ? getenv("ZC_NF") : "build/zc_nf/zc_nf");
        if (getenv("ZC_PREFIX")) snprintf(file_prefix, sizeof file_prefix, "%s", getenv("ZC_PREFIX"));
        if (setup()) { printf("RESULT: FAIL (setup)\n"); return 1; }
        if (!strcmp(what, "guards") || !strcmp(what, "all")) guards();
        if (!strcmp(what, "stress") || !strcmp(what, "all"))
                stress(argc > 2 ? (unsigned)atoi(argv[2]) : 20, argc > 3 ? (uint32_t)atoi(argv[3]) : 100000);
        if (!strcmp(what, "clone1") || !strcmp(what, "all")) clone_test(1);
        if (!strcmp(what, "clone2")) clone_test(2);
        printf("RESULT: %s (%d failed checks)\n", fails ? "FAIL" : "PASS", fails);
        rte_eal_cleanup();
        return fails != 0;
}
