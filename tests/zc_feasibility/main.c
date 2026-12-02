/*
 * G0.1 feasibility: UMEM-like memzone + pinned-extbuf mbuf pool, shared with a
 * DPDK secondary process. No NIC, no AF_XDP. Primary spawns the secondary.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/wait.h>
#include <rte_eal.h>
#include <rte_lcore.h>
#include <rte_memzone.h>
#include <rte_mbuf.h>
#include <rte_mempool.h>
#include <rte_ring.h>
#include <rte_errno.h>

#define N_FRAMES 1024u
#define FRAME_SIZE 4096u
#define HEADROOM 256u
#define PKT_LEN 64u
#define N_SEND 16u
#define MZ_NAME "zc_umem"
#define POOL_NAME "zc_pool"
#define FAIL(...) do { fprintf(stderr, "FAIL: " __VA_ARGS__); fputc('\n', stderr); return 1; } while (0)

struct handoff { uintptr_t umem_va; uintptr_t buf_addr[N_SEND]; };

static int run_secondary(void) {
        const struct rte_memzone *mz = rte_memzone_lookup(MZ_NAME);
        struct rte_mempool *mp = rte_mempool_lookup(POOL_NAME);
        struct rte_ring *in = rte_ring_lookup("zc_in");
        struct rte_ring *out = rte_ring_lookup("zc_out");
        const struct rte_memzone *hz = rte_memzone_lookup("zc_handoff");
        struct rte_mbuf *m[N_SEND];
        unsigned n;

        if (!mz || !mp || !in || !out || !hz)
                FAIL("secondary lookup (mz=%p mp=%p in=%p out=%p)", (void *)mz, (void *)mp, (void *)in, (void *)out);
        if ((uintptr_t)mz->addr != ((struct handoff *)hz->addr)->umem_va)
                FAIL("memzone VA differs: secondary %p", mz->addr);
        printf("secondary: umem VA %p identical to primary\n", mz->addr);
        n = rte_ring_dequeue_burst(in, (void **)m, N_SEND, NULL);
        if (n != N_SEND)
                FAIL("secondary got %u mbufs", n);
        for (unsigned i = 0; i < n; i++) {
                uint8_t *p = rte_pktmbuf_mtod(m[i], uint8_t *);
                if ((uintptr_t)m[i]->buf_addr != ((struct handoff *)hz->addr)->buf_addr[i])
                        FAIL("buf_addr mismatch idx %u", i);
                if (p[0] != 0xA0 + i || p[PKT_LEN - 1] != 0xA0 + i)
                        FAIL("cookie mismatch idx %u", i);
                if (rte_mbuf_refcnt_read(m[i]) != 1 || m[i]->nb_segs != 1 ||
                    !RTE_MBUF_HAS_EXTBUF(m[i]) || !RTE_MBUF_HAS_PINNED_EXTBUF(m[i]))
                        FAIL("mbuf flags idx %u", i);
                p[1] = 0x5A; /* in-place mutation visible to primary */
        }
        /* odd indices: free in the secondary (NF drop path); even: return */
        unsigned ret = 0;
        for (unsigned i = 0; i < n; i++) {
                if (i & 1)
                        rte_pktmbuf_free(m[i]);
                else
                        m[ret++] = m[i];
        }
        if (rte_ring_enqueue_burst(out, (void **)m, ret, NULL) != ret)
                FAIL("return ring full");
        printf("secondary: verified %u, mutated, freed %u, returned %u\n", n, n - ret, ret);
        return 0;
}

struct iter { uint8_t *base; uint8_t seen[N_FRAMES]; unsigned bad; };
static void iter_cb(struct rte_mempool *mp, void *arg, void *obj, unsigned idx) {
        struct iter *it = arg; struct rte_mbuf *m = obj;
        uint64_t off = (uint8_t *)m->buf_addr - it->base;
        (void)mp; (void)idx;
        if (off % FRAME_SIZE || off / FRAME_SIZE >= N_FRAMES || it->seen[off / FRAME_SIZE]++)
                it->bad++;
}

static int run_primary(const char *self, int argc, char **argv) {
        const struct rte_memzone *mz, *hz;
        struct rte_mempool *mp;
        struct rte_ring *in, *out;
        struct rte_pktmbuf_extmem ext;
        struct rte_mbuf *m[N_SEND], *r[N_SEND];
        struct handoff *h;
        struct iter it;
        int sock = (int)rte_socket_id();
        pid_t pid;
        int st;

        mz = rte_memzone_reserve_aligned(MZ_NAME, (size_t)N_FRAMES * FRAME_SIZE, sock,
                                         RTE_MEMZONE_2MB, 2u << 20);
        if (!mz) FAIL("memzone: %s", rte_strerror(rte_errno));
        hz = rte_memzone_reserve("zc_handoff", sizeof(*h), sock, 0);
        if (!hz) FAIL("handoff memzone");
        h = hz->addr; memset(h, 0, sizeof(*h)); h->umem_va = (uintptr_t)mz->addr;
        printf("primary: umem VA %p len %zu socket %d hugepage_sz %lu\n",
               mz->addr, mz->len, mz->socket_id, (unsigned long)mz->hugepage_sz);
        memset(mz->addr, 0, mz->len);

        ext = (struct rte_pktmbuf_extmem){ .buf_ptr = mz->addr, .buf_iova = RTE_BAD_IOVA,
                .buf_len = (size_t)N_FRAMES * FRAME_SIZE, .elt_size = FRAME_SIZE };
        mp = rte_pktmbuf_pool_create_extbuf(POOL_NAME, N_FRAMES, 0, 0, FRAME_SIZE, sock, &ext, 1);
        if (!mp) FAIL("pool: %s", rte_strerror(rte_errno));

        memset(&it, 0, sizeof(it)); it.base = mz->addr;
        rte_mempool_obj_iter(mp, iter_cb, &it);
        for (unsigned i = 0; i < N_FRAMES; i++) if (it.seen[i] != 1) it.bad++;
        if (it.bad) FAIL("frame<->mbuf not a bijection (bad=%u)", it.bad);
        printf("primary: %u mbufs <-> %u frames bijection OK\n", N_FRAMES, N_FRAMES);

        in = rte_ring_create("zc_in", 64, sock, RING_F_SP_ENQ | RING_F_SC_DEQ);
        out = rte_ring_create("zc_out", 64, sock, RING_F_SP_ENQ | RING_F_SC_DEQ);
        if (!in || !out) FAIL("rings");

        for (unsigned i = 0; i < N_SEND; i++) {
                struct rte_mbuf *x = rte_pktmbuf_alloc(mp);
                uint8_t *p;
                if (!x) FAIL("alloc");
                x->data_off = HEADROOM; x->data_len = x->pkt_len = PKT_LEN;
                p = rte_pktmbuf_mtod(x, uint8_t *);
                memset(p, 0xA0 + i, PKT_LEN);
                h->buf_addr[i] = (uintptr_t)x->buf_addr;
                m[i] = x;
        }
        if (rte_mempool_in_use_count(mp) != N_SEND) FAIL("in_use");
        if (rte_ring_enqueue_burst(in, (void **)m, N_SEND, NULL) != N_SEND) FAIL("enqueue");

        pid = fork();
        if (pid == 0) {
                char *args[] = { (char *)self, "-l", "31", "--proc-type=secondary", "--file-prefix=zcfeas",
                                 "--no-pci", NULL };
                (void)argc; (void)argv;
                execv(self, args);
                _exit(127);
        }
        if (waitpid(pid, &st, 0) < 0 || !WIFEXITED(st) || WEXITSTATUS(st))
                FAIL("secondary exit status 0x%x", st);

        unsigned got = rte_ring_dequeue_burst(out, (void **)r, N_SEND, NULL);
        if (got != N_SEND / 2) FAIL("returned %u", got);
        for (unsigned i = 0; i < got; i++) {
                uint8_t *p = rte_pktmbuf_mtod(r[i], uint8_t *);
                if (p[1] != 0x5A) FAIL("mutation not visible");
                if ((uintptr_t)r[i]->buf_addr != h->buf_addr[2 * i]) FAIL("returned wrong frame");
        }
        printf("primary: %u in-place mutations by secondary visible, same buf_addr\n", got);

        /* Frames freed by the secondary must be back in the home pool. */
        if (rte_mempool_in_use_count(mp) != got) FAIL("pool in_use=%u expected %u after NF frees",
                                                      rte_mempool_in_use_count(mp), got);
        struct rte_mbuf *all[N_FRAMES]; unsigned a = 0; unsigned freed_seen = 0;
        while ((all[a] = rte_pktmbuf_alloc(mp)) != NULL) {
                for (unsigned i = 1; i < N_SEND; i += 2)
                        if ((uintptr_t)all[a]->buf_addr == h->buf_addr[i]) freed_seen++;
                if (!RTE_MBUF_HAS_PINNED_EXTBUF(all[a]) || (all[a]->ol_flags & EXT_ATTACHED_MBUF) == 0)
                        FAIL("realloc lost pinned/extbuf state");
                a++;
        }
        if (a != N_FRAMES - got) FAIL("realloc %u frames, expected %u", a, N_FRAMES - got);
        if (freed_seen != N_SEND / 2) FAIL("secondary-freed frames reallocated: %u of %u", freed_seen, N_SEND / 2);
        printf("primary: all %u secondary-freed frames reallocated with pinned buffers intact; pool conserved\n",
               freed_seen);
        for (unsigned i = 0; i < a; i++) rte_pktmbuf_free(all[i]);
        rte_pktmbuf_free_bulk(r, got);
        if (rte_mempool_in_use_count(mp) != 0) FAIL("leak at end");
        printf("G0.1 PASS\n");
        return 0;
}

int main(int argc, char **argv) {
        int ret = rte_eal_init(argc, argv);
        int rc;
        if (ret < 0) { fprintf(stderr, "eal init failed\n"); return 2; }
        rc = rte_eal_process_type() == RTE_PROC_PRIMARY ? run_primary(argv[0], argc, argv) : run_secondary();
        rte_eal_cleanup();
        return rc;
}
