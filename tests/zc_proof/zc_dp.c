/*
 * E2/E3: zero-copy datapath prototype on the real NICs (needs root, idle NICs).
 *
 * Exactly the design of ipc_zero_copy_final_plan.md, as a standalone program:
 *   - UMEM = 256 MiB DPDK memzone, registered with xsk_umem__create
 *   - port 0 socket first (owns the UMEM fill/completion rings), port 1 socket
 *     shares the UMEM with its own fill/completion rings (manager's order);
 *     ZC_FIRST=1 swaps the order (to chase the Phase 0 anomaly)
 *   - frame allocator = mbuf pool: fill rings are refilled with
 *     rte_pktmbuf_alloc_bulk(slice pool), completions free the frame's
 *     permanent mbuf back to its home pool, whichever port sent it
 *   - A2O/Port-1 ingress: the frame's own mbuf pointer goes to the NF
 *   - O2A/Port-1 egress: the TX descriptor address is recomputed from the mbuf
 *
 * Modes (what each received packet does):
 *   xfwd   port0 RX -> TX port1, port1 RX -> TX port0. No NF. Every frame is
 *          transmitted on the other port's socket (cross-slice TX at load).
 *   off    port0 RX -> native -> TX0          port1 RX -> NF -> TX1
 *   a2o    port0 RX -> native -> A2O -> NF -> TX1   port1 RX -> NF -> TX1
 *   o2a    port0 RX -> native -> TX0          port1 RX -> NF -> O2A -> native -> TX0
 *   bidir  port0 RX -> A2O -> NF -> TX1       port1 RX -> NF -> O2A -> TX0
 *
 * Per-packet proof: the receiving worker writes a stamp (magic, frame, seq)
 * into the packet in place; the NF checks it and writes a marker in place;
 * the transmitting worker checks that the TX descriptor address equals the
 * RX descriptor address and that the stamp and NF marker are in the bytes it
 * is about to send. A global table checks every frame ownership transition.
 *
 * Usage: zc_dp <EAL> -- <mode> <secs> [drop_ppm] [nf_kill_at_s]
 * Env:   ZC_NF=path/to/zc_nf  ZC_FIRST=0|1  ZC_IP0/ZC_IP1 (test dst IPs, dotted)
 */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <arpa/inet.h>
#include <errno.h>
#include <net/if.h>
#include <signal.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/resource.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <linux/if_link.h>
#include <linux/if_xdp.h>
#include <xdp/xsk.h>
#include <rte_cycles.h>
#include <rte_eal.h>
#include <rte_errno.h>
#include <rte_launch.h>
#include <rte_lcore.h>
#include <rte_mbuf_pool_ops.h>
#include "zc_common.h"

#define BURST 64
#define RING_SZ 8192u
#define POOL_CACHE 256

static const char *DUT[2] = { "enp129s0f0np0", "enp129s0f1np1" };
static const char *GEN[2] = { "enp193s0f0np0", "enp193s0f1np1" };
static uint8_t dutmac[2][6], genmac[2][6];
static uint32_t test_ip[2];

enum { M_XFWD, M_OFF, M_A2O, M_O2A, M_BIDIR };
static const char *mode_name[] = { "xfwd", "off", "a2o", "o2a", "bidir" };
static int mode;

static struct zc_shared *S;
static struct rte_mempool *POOL[2];
static struct rte_ring *TO_NF, *OUT_TX1, *OUT_O2A;
static uint8_t *UMEM;
static uint64_t rx_addr[ZC_NFR]; /* RX descriptor address of the frame's current packet */
/* per-frame history (each slice is posted and received only by its own port's worker) */
static uint32_t n_post[ZC_NFR], n_rx[ZC_NFR];
static uint64_t t_post[ZC_NFR], t_rx[ZC_NFR], t_free[ZC_NFR];
static uint32_t rx_len_hist[ZC_NFR];
static int diag_printed;
static volatile int stop_workers;
static int fails;
static char nf_path[512], file_prefix[64] = "zcproof";

#define CHECK(c, ...) do { int c_ = (c); printf("  %s ", c_ ? "ok  " : "FAIL"); printf(__VA_ARGS__); \
                           printf("\n"); if (!c_) fails++; } while (0)

struct port {
        int id;
        struct xsk_socket *xsk;
        struct xsk_ring_cons rx, cq;
        struct xsk_ring_prod tx, fq;
        struct xsk_ring_cons *cqp;
        struct xsk_ring_prod *fqp;
        int zerocopy;
        /* stats (owned by the port's worker) */
        uint64_t posted, nrx, rx_test, ignored, ntx, completed, tx_ring_full, nf_ring_full, alloc_fail;
        uint64_t to_nf, from_nf, wrong_slice, not_posted_here, bad_completion;
        uint64_t id_addr_mismatch, id_stamp_bad, id_mark_bad, guard_reject, wakeups, stalls;
        uint32_t seq;
} P[2];

/* ------------------------------------------------------------------ setup */
static int getmac(const char *ifn, uint8_t *mac) {
        char p[128];
        unsigned m[6];
        FILE *f;
        snprintf(p, sizeof p, "/sys/class/net/%s/address", ifn);
        f = fopen(p, "r");
        if (!f) return -1;
        if (fscanf(f, "%x:%x:%x:%x:%x:%x", &m[0], &m[1], &m[2], &m[3], &m[4], &m[5]) != 6) { fclose(f); return -1; }
        fclose(f);
        for (int i = 0; i < 6; i++) mac[i] = (uint8_t)m[i];
        return 0;
}

struct iter { uint32_t seen[ZC_NFR]; unsigned bad; };
static void iter_cb(struct rte_mempool *mp, void *arg, void *obj, unsigned idx) {
        struct iter *it = arg;
        struct rte_mbuf *m = obj;
        uintptr_t off = (uintptr_t)m->buf_addr - S->umem_va;
        uint32_t f = (uint32_t)(off / ZC_FSZ);
        (void)idx;
        if (off % ZC_FSZ || f >= ZC_NFR || (mp == POOL[0]) != (f < ZC_HALF) || it->seen[f]++) { it->bad++; return; }
        S->frame_mbuf[f] = m;
}

static int setup_memory(void) {
        const struct rte_memzone *um, *sz;
        struct rte_pktmbuf_extmem e[2];
        static struct iter it;
        int sock = (int)rte_socket_id();
        um = rte_memzone_reserve_aligned(ZC_MZ_UMEM, (size_t)ZC_NFR * ZC_FSZ, sock, RTE_MEMZONE_2MB, 2u << 20);
        sz = rte_memzone_reserve(ZC_MZ_SHARED, sizeof(struct zc_shared), sock, 0);
        if (!um || !sz) { printf("memzone: %s\n", rte_strerror(rte_errno)); return -1; }
        S = sz->addr;
        memset(S, 0, sizeof(*S));
        UMEM = um->addr;
        S->umem_va = (uintptr_t)um->addr;
        S->umem_len = um->len;
        memset(UMEM, 0, um->len);
        for (int i = 0; i < 2; i++) {
                e[i] = (struct rte_pktmbuf_extmem){ .buf_ptr = UMEM + (size_t)i * ZC_HALF * ZC_FSZ,
                                                    .buf_iova = RTE_BAD_IOVA,
                                                    .buf_len = (size_t)ZC_HALF * ZC_FSZ, .elt_size = ZC_FSZ };
                POOL[i] = rte_pktmbuf_pool_create_extbuf(i ? ZC_POOL_B : ZC_POOL_A, ZC_HALF, POOL_CACHE, 0, ZC_FSZ,
                                                         sock, &e[i], 1);
                if (!POOL[i]) { printf("pool: %s\n", rte_strerror(rte_errno)); return -1; }
        }
        rte_mempool_obj_iter(POOL[0], iter_cb, &it);
        rte_mempool_obj_iter(POOL[1], iter_cb, &it);
        for (uint32_t f = 0; f < ZC_NFR; f++) if (it.seen[f] != 1) it.bad++;
        CHECK(it.bad == 0, "UMEM memzone %p, %zu MiB on socket %d; %u pinned mbufs, bijection ok", (void *)UMEM,
              um->len >> 20, um->socket_id, ZC_NFR);
        /* single-consumer / single-producer where possible: a killed NF cannot wedge an SP/SC ring end */
        TO_NF = rte_ring_create(ZC_RING_TO_NF, ZC_RING_SIZE, sock, RING_F_SC_DEQ);
        OUT_TX1 = rte_ring_create(ZC_RING_OUT_TX1, ZC_RING_SIZE, sock, RING_F_SP_ENQ | RING_F_SC_DEQ);
        OUT_O2A = rte_ring_create(ZC_RING_OUT_O2A, ZC_RING_SIZE, sock, RING_F_SP_ENQ | RING_F_SC_DEQ);
        return it.bad || !TO_NF || !OUT_TX1 || !OUT_O2A ? -1 : 0;
}

static int open_port(struct port *p, struct xsk_umem *umem, int shared, struct xsk_ring_prod *ufq,
                     struct xsk_ring_cons *ucq) {
        struct xsk_socket_config c;
        struct xdp_options opt;
        socklen_t ol = sizeof(opt);
        int r;
        memset(&c, 0, sizeof c);
        c.rx_size = getenv("ZC_RX_RING") ? (uint32_t)atoi(getenv("ZC_RX_RING")) : RING_SZ;
        c.tx_size = RING_SZ;
        c.libbpf_flags = 0; /* libxdp loads its default XSK redirect program */
        c.xdp_flags = XDP_FLAGS_DRV_MODE;
        c.bind_flags = XDP_ZEROCOPY | XDP_USE_NEED_WAKEUP;
        if (shared)
                r = xsk_socket__create_shared(&p->xsk, DUT[p->id], 0, umem, &p->rx, &p->tx, &p->fq, &p->cq, &c);
        else
                r = xsk_socket__create(&p->xsk, DUT[p->id], 0, umem, &p->rx, &p->tx, &c);
        if (r) { printf("  socket port%d: %s\n", p->id, strerror(-r)); return r; }
        p->fqp = shared ? &p->fq : ufq;
        p->cqp = shared ? &p->cq : ucq;
        if (getsockopt(xsk_socket__fd(p->xsk), SOL_XDP, XDP_OPTIONS, &opt, &ol) == 0)
                p->zerocopy = !!(opt.flags & XDP_OPTIONS_ZEROCOPY);
        return 0;
}

/* --------------------------------------------------------------- datapath */
static inline uint8_t *frame_ptr(uint64_t addr) { return UMEM + addr; }

static inline void set_l2(uint8_t *pkt, int out_port) {
        memcpy(pkt, genmac[out_port], 6); /* 12-byte header rewrite in place */
        memcpy(pkt + 6, dutmac[out_port], 6);
}

static uint32_t fq_cap; /* ZC_FQ_CAP: max frames handed to the kernel and not yet returned on RX (0 = no cap) */
static void refill(struct port *p) {
        struct rte_mbuf *m[256];
        uint32_t idx = 0, n = xsk_prod_nb_free(p->fqp, 256);
        if (fq_cap) {
                uint64_t out = p->posted - p->nrx - p->not_posted_here;
                n = out >= fq_cap ? 0 : (fq_cap - out < n ? (uint32_t)(fq_cap - out) : n);
        }
        if (n < 32) return;
        n = n > 256 ? 256 : n & ~31u;
        if (rte_pktmbuf_alloc_bulk(POOL[p->id], m, n) != 0) {
                n = 32;
                if (rte_pktmbuf_alloc_bulk(POOL[p->id], m, n) != 0) { p->alloc_fail++; return; }
        }
        if (xsk_ring_prod__reserve(p->fqp, n, &idx) != n) { rte_pktmbuf_free_bulk(m, n); return; }
        for (uint32_t i = 0; i < n; i++) {
                uint32_t f = zc_frame_of_mbuf(S, m[i]);
                zc_trans(S, f, S_FREE, p->id ? S_FQ1 : S_FQ0);
                n_post[f]++;
                t_post[f] = rte_rdtsc();
                *xsk_ring_prod__fill_addr(p->fqp, idx + i) = (uint64_t)f * ZC_FSZ;
        }
        xsk_ring_prod__submit(p->fqp, n);
        p->posted += n;
        if (xsk_ring_prod__needs_wakeup(p->fqp)) recvfrom(xsk_socket__fd(p->xsk), NULL, 0, MSG_DONTWAIT, NULL, NULL);
}

static inline void free_frame(uint32_t f, uint8_t from) {
        t_free[f] = rte_rdtsc();
        zc_trans(S, f, from, S_FREE);
        rte_pktmbuf_free(S->frame_mbuf[f]);
}

/* Submit frames on port q's TX ring. Frames that do not fit are freed (counted). */
struct txe { uint64_t addr; uint32_t len; uint32_t f; uint8_t from; };
static void tx_burst(struct port *q, struct txe *t, unsigned n) {
        uint32_t idx = 0;
        unsigned k = xsk_ring_prod__reserve(&q->tx, n, &idx);
        for (unsigned i = 0; i < k; i++) {
                struct xdp_desc *d = xsk_ring_prod__tx_desc(&q->tx, idx + i);
                zc_trans(S, t[i].f, t[i].from, q->id ? S_TX1 : S_TX0);
                d->addr = t[i].addr;
                d->len = t[i].len;
        }
        if (k) xsk_ring_prod__submit(&q->tx, k);
        q->ntx += k;
        for (unsigned i = k; i < n; i++) { q->tx_ring_full++; free_frame(t[i].f, t[i].from); }
}

static inline int is_test_pkt(const uint8_t *pkt, uint32_t len, int port) {
        uint32_t dip;
        if (len < ZC_MARK_OFF + 4 || pkt[12] != 0x08 || pkt[13] != 0x00 || pkt[23] != 17) return 0;
        memcpy(&dip, pkt + 30, 4);
        return dip == test_ip[port];
}

/* identity check right before a frame is handed to the TX ring */
static inline void check_identity(struct port *q, uint64_t addr, uint32_t f, int expect_mark) {
        const struct zc_stamp *sp = (const struct zc_stamp *)(frame_ptr(addr) + ZC_STAMP_OFF);
        if (addr != rx_addr[f]) q->id_addr_mismatch++;
        if (sp->magic != ZC_MAGIC || sp->frame != f) q->id_stamp_bad++;
        if (expect_mark && *(const uint32_t *)(frame_ptr(addr) + ZC_MARK_OFF) != zc_nf_mark(f)) q->id_mark_bad++;
}

static void do_rx(struct port *p) {
        struct port *o = &P[1 - p->id];
        struct txe tx_same[BURST], tx_other[BURST];
        struct rte_mbuf *nf[BURST];
        unsigned ns = 0, no = 0, nn = 0;
        uint32_t idx = 0, n = xsk_ring_cons__peek(&p->rx, BURST, &idx);
        uint8_t fq_state = p->id ? S_FQ1 : S_FQ0;
        if (!n) return;
        for (uint32_t i = 0; i < n; i++) {
                const struct xdp_desc *d = xsk_ring_cons__rx_desc(&p->rx, idx + i);
                uint64_t addr = d->addr;
                uint32_t f = (uint32_t)(addr / ZC_FSZ), len = d->len;
                uint8_t *pkt = frame_ptr(addr);
                struct zc_stamp *sp;
                if ((f < ZC_HALF) != (p->id == 0)) p->wrong_slice++;
                if (f >= ZC_NFR || S->state[f] != fq_state) {
                        if (f < ZC_NFR && diag_printed < 12) {
                                uint64_t now = rte_rdtsc(), hz = rte_get_tsc_hz() / 1000000;
                                diag_printed++;
                                printf("  RX DIAG port%d frame %u state %s: posted %u times, received %u times; "
                                       "us since last post %lu, last rx %lu, last free %lu; this desc addr 0x%lx len %u, "
                                       "previous rx len %u; rx batch %u/%u\n",
                                       p->id, f, zc_state_name[S->state[f] < S_MAX ? S->state[f] : 0], n_post[f], n_rx[f],
                                       (unsigned long)((now - t_post[f]) / hz), (unsigned long)((now - t_rx[f]) / hz),
                                       t_free[f] ? (unsigned long)((now - t_free[f]) / hz) : 0ul, (unsigned long)addr, len,
                                       rx_len_hist[f], i, n);
                                fflush(stdout);
                        }
                        p->not_posted_here++;
                        zc_trans(S, f, fq_state, fq_state); /* records the violation with the found state */
                        continue;                            /* never touch a frame we do not own */
                }
                p->nrx++;
                n_rx[f]++;
                t_rx[f] = rte_rdtsc();
                rx_len_hist[f] = len;
                if (!is_test_pkt(pkt, len, p->id)) { p->ignored++; free_frame(f, fq_state); continue; }
                p->rx_test++;
                rx_addr[f] = addr;
                sp = (struct zc_stamp *)(pkt + ZC_STAMP_OFF);
                sp->magic = ZC_MAGIC; sp->frame = f; sp->seq = p->seq++;
                if (mode == M_XFWD) {
                        set_l2(pkt, o->id);
                        check_identity(o, addr, f, 0);
                        tx_other[no++] = (struct txe){ addr, len, f, fq_state };
                } else if (p->id == 0 && (mode == M_OFF || mode == M_O2A)) {
                        /* native chain: holder (addr, len); payload stays put */
                        zc_trans(S, f, S_FQ0, S_NATIVE);
                        set_l2(pkt, 0);
                        check_identity(p, addr, f, 0);
                        tx_same[ns++] = (struct txe){ addr, len, f, S_NATIVE };
                } else {
                        /* A2O (port 0) or Port-1 ingress: the frame's own mbuf, no alloc, no copy */
                        struct rte_mbuf *m = S->frame_mbuf[f];
                        zc_trans(S, f, fq_state, S_NF);
                        m->data_off = (uint16_t)(addr - (uint64_t)f * ZC_FSZ);
                        m->data_len = (uint16_t)len;
                        m->pkt_len = len;
                        m->nb_segs = 1;
                        m->next = NULL;
                        m->port = (uint16_t)p->id;
                        m->udata64 = (p->id == 1 && (mode == M_O2A || mode == M_BIDIR)) ? ZC_R_O2A : ZC_R_TX1;
                        nf[nn++] = m;
                }
        }
        xsk_ring_cons__release(&p->rx, n);
        if (ns) tx_burst(p, tx_same, ns);
        if (no) tx_burst(o, tx_other, no);
        if (nn) {
                unsigned k = rte_ring_enqueue_burst(TO_NF, (void **)nf, nn, NULL);
                p->to_nf += k;
                for (unsigned i = k; i < nn; i++) { p->nf_ring_full++; free_frame(zc_frame_of_mbuf(S, nf[i]), S_NF); }
        }
}

/* NF egress for this port: port 1 drains OUT_TX1, port 0 drains OUT_O2A (O2A -> native -> TX0). */
static void do_nf_egress(struct port *p) {
        struct rte_mbuf *m[BURST];
        struct txe t[BURST];
        unsigned nt = 0, n = rte_ring_dequeue_burst(p->id ? OUT_TX1 : OUT_O2A, (void **)m, BURST, NULL);
        for (unsigned i = 0; i < n; i++) {
                uint32_t f;
                uint64_t addr;
                int g = zc_guard(S, m[i], POOL[0], POOL[1]);
                if (g) { p->guard_reject++; continue; } /* left in place; the audit will report it */
                f = zc_frame_of_mbuf(S, m[i]);
                addr = (uint64_t)f * ZC_FSZ + m[i]->data_off; /* = buf_addr - umem_base + data_off */
                p->from_nf++;
                if (p->id == 0) zc_trans(S, f, S_NF, S_NATIVE); /* O2A: becomes a native holder again */
                set_l2(frame_ptr(addr), p->id);
                check_identity(p, addr, f, 1);
                t[nt++] = (struct txe){ addr, m[i]->data_len, f, p->id == 0 ? S_NATIVE : S_NF };
        }
        if (nt) tx_burst(p, t, nt);
}

static void do_cq(struct port *p) {
        struct rte_mbuf *m[256];
        uint32_t idx = 0, n = xsk_ring_cons__peek(p->cqp, 256, &idx);
        unsigned k = 0;
        uint8_t txs = p->id ? S_TX1 : S_TX0;
        for (uint32_t i = 0; i < n; i++) {
                uint64_t addr = *xsk_ring_cons__comp_addr(p->cqp, idx + i);
                uint32_t f = (uint32_t)(addr / ZC_FSZ);
                if (f >= ZC_NFR || !zc_trans(S, f, txs, S_FREE)) {
                        if (p->bad_completion++ == 0)
                                printf("  CQ DEBUG port%d first bad completion: addr 0x%lx n %u idx %u | cq prod %u cons %u "
                                       "cached p/c %u/%u | tx prod %u cons %u | posted %lu ntx %lu completed %lu\n",
                                       p->id, (unsigned long)addr, n, idx, *p->cqp->producer, *p->cqp->consumer,
                                       p->cqp->cached_prod, p->cqp->cached_cons, *p->tx.producer, *p->tx.consumer,
                                       (unsigned long)p->posted, (unsigned long)p->ntx, (unsigned long)p->completed);
                        continue;
                }
                m[k++] = S->frame_mbuf[f]; /* home pool by mbuf, whichever port sent it */
        }
        if (n) xsk_ring_cons__release(p->cqp, n);
        if (k) rte_pktmbuf_free_bulk(m, k);
        p->completed += k;
}

static int worker(void *arg) {
        struct port *p = arg;
        int fd = xsk_socket__fd(p->xsk);
        uint64_t hz = rte_get_tsc_hz(), next_stall = rte_rdtsc() + 2 * hz;
        unsigned stall_ms = getenv("ZC_STALL_MS") && p->id == 1 ? (unsigned)atoi(getenv("ZC_STALL_MS")) : 0;
        zc_who = p->id ? "port1 worker" : "port0 worker";
        while (!stop_workers) {
                if (stall_ms && rte_rdtsc() > next_stall && !stop_workers) {
                        /* fault injection: the RX worker stops polling (preemption, a slow stage...) */
                        uint64_t until = rte_rdtsc() + stall_ms * hz / 1000;
                        while (rte_rdtsc() < until) rte_pause();
                        next_stall = rte_rdtsc() + 2 * hz;
                        p->stalls++;
                }
                refill(p);
                do_rx(p);
                if (mode != M_XFWD) do_nf_egress(p);
                do_cq(p);
                if (xsk_ring_prod__needs_wakeup(&p->tx)) { p->wakeups++; sendto(fd, NULL, 0, MSG_DONTWAIT, NULL, 0); }
        }
        for (int i = 0; i < 2; i++)
                rte_mempool_cache_flush(rte_mempool_default_cache(POOL[i], rte_lcore_id()), POOL[i]);
        return 0;
}

/* --------------------------------------------------------------- NF control */
static pid_t start_nf(void) {
        char pref[80];
        pid_t pid;
        snprintf(pref, sizeof pref, "--file-prefix=%s", file_prefix);
        S->nf_ready = 0;
        S->stop = 0;
        pid = fork();
        if (pid == 0) {
                char *args[] = { nf_path, "-l", "27", "--proc-type=secondary", pref, "--no-pci", "--log-level=4", NULL };
                execv(nf_path, args);
                _exit(127);
        }
        for (int i = 0; i < 1000 && !S->nf_ready; i++) {
                int st;
                if (waitpid(pid, &st, WNOHANG) == pid) return -1;
                rte_delay_ms(10);
        }
        return S->nf_ready ? pid : -1;
}

static unsigned count_state(uint8_t s) {
        unsigned c = 0;
        for (uint32_t f = 0; f < ZC_NFR; f++) c += S->state[f] == s;
        return c;
}

static void print_xdp_stats(struct port *p) {
        struct xdp_statistics st;
        socklen_t l = sizeof st;
        if (!getsockopt(xsk_socket__fd(p->xsk), SOL_XDP, XDP_STATISTICS, &st, &l))
                printf("  port%d kernel xdp_statistics: rx_dropped %llu rx_invalid_descs %llu tx_invalid_descs %llu "
                       "rx_ring_full %llu rx_fill_ring_empty_descs %llu tx_ring_empty_descs %llu\n",
                       p->id, (unsigned long long)st.rx_dropped, (unsigned long long)st.rx_invalid_descs,
                       (unsigned long long)st.tx_invalid_descs, (unsigned long long)st.rx_ring_full,
                       (unsigned long long)st.rx_fill_ring_empty_descs, (unsigned long long)st.tx_ring_empty_descs);
}

static void print_port(struct port *p) {
        printf("  port%d: posted %lu rx %lu (test %lu, other %lu) to_nf %lu from_nf %lu tx %lu completed %lu | "
               "drops: tx_ring_full %lu nf_ring_full %lu alloc_fail %lu | wakeups %lu stalls %lu\n",
               p->id, (unsigned long)p->posted, (unsigned long)p->nrx, (unsigned long)p->rx_test,
               (unsigned long)p->ignored, (unsigned long)p->to_nf, (unsigned long)p->from_nf, (unsigned long)p->ntx,
               (unsigned long)p->completed, (unsigned long)p->tx_ring_full, (unsigned long)p->nf_ring_full,
               (unsigned long)p->alloc_fail, (unsigned long)p->wakeups, (unsigned long)p->stalls);
        printf("  port%d: violations: wrong_slice %lu not_posted_here %lu bad_completion %lu guard_reject %lu | "
               "identity: addr_mismatch %lu stamp_bad %lu nf_mark_bad %lu\n",
               p->id, (unsigned long)p->wrong_slice, (unsigned long)p->not_posted_here,
               (unsigned long)p->bad_completion, (unsigned long)p->guard_reject, (unsigned long)p->id_addr_mismatch,
               (unsigned long)p->id_stamp_bad, (unsigned long)p->id_mark_bad);
}

int main(int argc, char **argv) {
        int r = rte_eal_init(argc, argv);
        struct xsk_umem *umem;
        struct xsk_umem_config uc = { .fill_size = RING_SZ, .comp_size = RING_SZ, .frame_size = ZC_FSZ,
                                      .frame_headroom = 0, .flags = 0 };
        static struct xsk_ring_prod ufq; /* libxdp 1.6.3 leaves cached_prod (fill) and cached_prod/cons (comp) */
        static struct xsk_ring_cons ucq; /* uninitialised: these structs MUST start zeroed */
        struct rlimit rl = { RLIM_INFINITY, RLIM_INFINITY };
        unsigned secs, kill_at, kill_every, kills = 0, lc[2];
        uint32_t drop_ppm;
        int first, second, nf_st = 0;
        pid_t nf = -1;
        uint64_t t0, hz;
        unsigned long leaked_nf = 0, missing = 0;

        if (r < 0) return 2;
        argc -= r; argv += r;
        if (argc < 3) { fprintf(stderr, "usage: zc_dp <EAL> -- <xfwd|off|a2o|o2a|bidir> <secs> [drop_ppm] [kill_at]\n"); return 2; }
        for (mode = 0; mode < 5 && strcmp(argv[1], mode_name[mode]); mode++) ;
        if (mode == 5) return 2;
        secs = (unsigned)atoi(argv[2]);
        drop_ppm = argc > 3 ? (uint32_t)atoi(argv[3]) : 0;
        kill_at = argc > 4 ? (unsigned)atoi(argv[4]) : 0;
        kill_every = getenv("ZC_KILL_EVERY") ? (unsigned)atoi(getenv("ZC_KILL_EVERY")) : 0;
        first = getenv("ZC_FIRST") ? atoi(getenv("ZC_FIRST")) & 1 : 0;
        second = 1 - first;
        snprintf(nf_path, sizeof nf_path, "%s", getenv("ZC_NF") ? getenv("ZC_NF") : "build/zc_nf/zc_nf");
        test_ip[0] = inet_addr(getenv("ZC_IP0") ? getenv("ZC_IP0") : "198.18.0.1");
        test_ip[1] = inet_addr(getenv("ZC_IP1") ? getenv("ZC_IP1") : "198.18.1.1");
        setrlimit(RLIMIT_MEMLOCK, &rl);
        fq_cap = getenv("ZC_FQ_CAP") ? (uint32_t)atoi(getenv("ZC_FQ_CAP")) : 0;
        if (fq_cap) printf("  frames outstanding in the kernel capped at %u (RX ring %u)\n", fq_cap, RING_SZ);
        for (int i = 0; i < 2; i++)
                if (getmac(DUT[i], dutmac[i]) || getmac(GEN[i], genmac[i])) { printf("mac lookup failed\n"); return 2; }
        lc[0] = rte_get_next_lcore(-1, 1, 0);
        lc[1] = rte_get_next_lcore(lc[0], 1, 0);
        if (lc[1] >= RTE_MAX_LCORE) { printf("need 3 lcores\n"); return 2; }
        printf("== zc_dp mode %s, %u s, NF drop %u ppm, NF kill at %u s, first socket port%d, mempool ops %s ==\n",
               mode_name[mode], secs, drop_ppm, kill_at, first, rte_mbuf_best_mempool_ops());
        if (setup_memory()) { printf("RESULT: FAIL (memory)\n"); return 1; }

        memset(&ufq, 0, sizeof ufq);
        memset(&ucq, 0, sizeof ucq);
        if (getenv("ZC_DIRTY_RINGS")) { /* reproduce the Phase 0 bug: ring structs left as stack garbage */
                memset(&ufq, 0x41, sizeof ufq);
                memset(&ucq, 0x41, sizeof ucq);
                printf("  NOTE: UMEM fill/completion ring structs deliberately left non-zero (ZC_DIRTY_RINGS)\n");
        }
        r = xsk_umem__create(&umem, UMEM, (uint64_t)ZC_NFR * ZC_FSZ, &ufq, &ucq, &uc);
        CHECK(r == 0, "xsk_umem__create over the 256 MiB DPDK memzone (%s)", r ? strerror(-r) : "ok");
        if (r) return 1;
        P[0].id = 0; P[1].id = 1;
        r = open_port(&P[first], umem, 0, &ufq, &ucq);
        CHECK(r == 0, "port%d bound first (owns UMEM fill/completion rings)", first);
        if (r) return 1;
        r = open_port(&P[second], umem, 1, NULL, NULL);
        CHECK(r == 0, "port%d bound with shared UMEM and its own fill/completion rings", second);
        if (r) return 1;
        CHECK(P[0].zerocopy && P[1].zerocopy, "kernel reports XDP_OPTIONS_ZEROCOPY on both sockets (port0 %d, port1 %d)",
              P[0].zerocopy, P[1].zerocopy);

        if (mode != M_XFWD) {
                S->drop_ppm = drop_ppm;
                S->nf_work_cycles = getenv("ZC_NF_WORK") ? (uint32_t)atoi(getenv("ZC_NF_WORK")) : 0;
                nf = start_nf();
                CHECK(nf > 0, "NF secondary process started on lcore 27");
                if (nf <= 0) return 1;
        }
        for (int i = 0; i < 2; i++)
                printf("  ring dbg port%d: fq prod %u cons %u cached p/c %u/%u size %u | cq prod %u cons %u cached p/c %u/%u size %u | fq@%p cq@%p\n",
                       i, *P[i].fqp->producer, *P[i].fqp->consumer, P[i].fqp->cached_prod, P[i].fqp->cached_cons,
                       P[i].fqp->size, *P[i].cqp->producer, *P[i].cqp->consumer, P[i].cqp->cached_prod,
                       P[i].cqp->cached_cons, P[i].cqp->size, (void *)P[i].fqp->ring, (void *)P[i].cqp->ring);
        if (getenv("ZC_STALL_MS")) printf("  fault injection: port1 worker stalls %s ms every 2 s\n", getenv("ZC_STALL_MS"));
        for (int i = 0; i < 2; i++) /* pre-fill the whole fill ring before traffic */
                for (int k = 0; k < (int)(RING_SZ / 256); k++) refill(&P[i]);
        for (int i = 0; i < 2; i++)
                printf("  ring dbg after prefill port%d: fq prod %u cons %u cached p/c %u/%u | cq prod %u cons %u cached p/c %u/%u\n",
                       i, *P[i].fqp->producer, *P[i].fqp->consumer, P[i].fqp->cached_prod, P[i].fqp->cached_cons,
                       *P[i].cqp->producer, *P[i].cqp->consumer, P[i].cqp->cached_prod, P[i].cqp->cached_cons);
        rte_eal_remote_launch(worker, &P[0], lc[0]);
        rte_eal_remote_launch(worker, &P[1], lc[1]);
        printf("READY (port0 worker lcore %u, port1 worker lcore %u)\n", lc[0], lc[1]);
        fflush(stdout);

        hz = rte_get_timer_hz();
        t0 = rte_get_timer_cycles();
        for (unsigned s = 1; s <= secs; s++) {
                while (rte_get_timer_cycles() - t0 < s * hz) rte_pause();
                printf("  t=%3us p0 rx %lu tx %lu | p1 rx %lu tx %lu | nf seen %lu | violations %ld\n", s,
                       (unsigned long)P[0].rx_test, (unsigned long)P[0].ntx, (unsigned long)P[1].rx_test,
                       (unsigned long)P[1].ntx, (unsigned long)S->nf.seen, (long)rte_atomic64_read(&S->violations));
                fflush(stdout);
                if (kill_at && s >= kill_at && nf > 0 &&
                    (s == kill_at || (kill_every && (s - kill_at) % kill_every == 0 && s + 3 < secs))) {
                        unsigned held;
                        kill(nf, SIGKILL);
                        waitpid(nf, &nf_st, 0);
                        kills++;
                        held = count_state(S_NF);
                        printf("  NF KILLED at t=%us (SIGKILL). Frames DPDK-owned right after: %u (in rings: %u)\n", s, held,
                               rte_ring_count(TO_NF) + rte_ring_count(OUT_TX1) + rte_ring_count(OUT_O2A));
                        if (getenv("ZC_KILL_CACHE_RESET")) {
                                /* The dead NF's per-lcore mempool caches live in shared memory and may be torn
                                 * (killed mid-put/flush). Discard them before anyone reuses lcore 27; the frames
                                 * they held are recovered by the reclaim audit. */
                                unsigned lost = 0;
                                for (int i = 0; i < 2; i++) {
                                        struct rte_mempool_cache *c = rte_mempool_default_cache(POOL[i], 27);
                                        lost += c->len;
                                        c->len = 0;
                                }
                                printf("  discarded the dead NF's mempool caches (%u entries)\n", lost);
                        }
                        if (getenv("ZC_KILL_RING_REPAIR")) {
                                /* The NF is the only consumer of TO_NF and the only producer of the OUT rings.
                                 * A kill inside a dequeue/enqueue leaves head != tail on the NF's side; a reused
                                 * ring would later publish reserved-but-unwritten (stale) slots. Drop the
                                 * half-done operations; their frames are recovered by the reclaim audit. */
                                unsigned d_in = TO_NF->cons.head - TO_NF->cons.tail;
                                unsigned d_o1 = OUT_TX1->prod.head - OUT_TX1->prod.tail;
                                unsigned d_o2 = OUT_O2A->prod.head - OUT_O2A->prod.tail;
                                TO_NF->cons.tail = TO_NF->cons.head;
                                OUT_TX1->prod.head = OUT_TX1->prod.tail;
                                OUT_O2A->prod.head = OUT_O2A->prod.tail;
                                printf("  ring repair: in-flight NF dequeue %u, enqueue %u/%u slots dropped\n", d_in, d_o1,
                                       d_o2);
                        }
                        rte_delay_ms(1000);
                        nf = start_nf();
                        printf("  NF restarted: %s\n", nf > 0 ? "ok" : "FAILED");
                        CHECK(nf > 0, "NF restarted after kill");
                }
        }

        /* Quiesce: traffic must have stopped (the runner stops pktgen before secs ends). */
        for (int i = 0; i < 300; i++) {
                if (!rte_ring_count(TO_NF) && !rte_ring_count(OUT_TX1) && !rte_ring_count(OUT_O2A) &&
                    !count_state(S_TX0) && !count_state(S_TX1) && !count_state(S_NATIVE))
                        break;
                rte_delay_ms(10);
        }
        stop_workers = 1;
        rte_eal_wait_lcore(lc[0]);
        rte_eal_wait_lcore(lc[1]);
        if (nf > 0) {
                S->stop = 1;
                waitpid(nf, &nf_st, 0);
        }
        printf("== results ==\n");
        print_port(&P[0]);
        print_port(&P[1]);
        print_xdp_stats(&P[0]);
        print_xdp_stats(&P[1]);
        if (mode != M_XFWD)
                printf("  NF: seen %lu mutated %lu dropped %lu returned %lu ring_full %lu bad shape/state/stamp/addr "
                       "%lu/%lu/%lu/%lu\n",
                       (unsigned long)S->nf.seen, (unsigned long)S->nf.mutated, (unsigned long)S->nf.dropped,
                       (unsigned long)S->nf.returned, (unsigned long)S->nf.ring_full, (unsigned long)S->nf.bad_shape,
                       (unsigned long)S->nf.bad_state, (unsigned long)S->nf.bad_stamp, (unsigned long)S->nf.bad_addr);

        /* --- correctness checks --- */
        {
                unsigned fq0 = count_state(S_FQ0), fq1 = count_state(S_FQ1), nfs = count_state(S_NF);
                unsigned other = count_state(S_NATIVE) + count_state(S_TX0) + count_state(S_TX1);
                uint64_t sent = P[0].ntx + P[1].ntx;
                CHECK(P[0].rx_test + P[1].rx_test > 0 && P[0].completed + P[1].completed == sent,
                      "every submitted TX descriptor completed exactly once (%lu submitted, %lu completed)",
                      (unsigned long)sent, (unsigned long)(P[0].completed + P[1].completed));
                CHECK(!P[0].wrong_slice && !P[1].wrong_slice && !P[0].not_posted_here && !P[1].not_posted_here,
                      "every RX frame was one this port had posted, in its own slice");
                CHECK(!P[0].bad_completion && !P[1].bad_completion && !P[0].guard_reject && !P[1].guard_reject,
                      "no unexpected completions, no guard rejects");
                CHECK(!P[0].id_addr_mismatch && !P[1].id_addr_mismatch && !P[0].id_stamp_bad && !P[1].id_stamp_bad &&
                      !P[0].id_mark_bad && !P[1].id_mark_bad,
                      "identity: every transmitted packet left from its RX address, with its stamp%s",
                      mode == M_XFWD ? "" : " and the NF's in-place marker");
                if (mode != M_XFWD)
                        CHECK(!S->nf.bad_shape && !S->nf.bad_state && !S->nf.bad_stamp && !S->nf.bad_addr,
                              "NF saw every packet as its own UMEM frame's pinned mbuf, stamp intact");
                CHECK(fq0 == P[0].posted - P[0].nrx && fq1 == P[1].posted - P[1].nrx,
                      "fill-ring accounting: %u frames still posted on port0 (expect %lu), %u on port1 (expect %lu)",
                      fq0, (unsigned long)(P[0].posted - P[0].nrx), fq1, (unsigned long)(P[1].posted - P[1].nrx));
                CHECK(other == 0, "after quiesce no frame is left in NATIVE/TX states (%u)", other);
                leaked_nf = nfs;
                if (kill_at)
                        printf("  frames still DPDK-owned after quiesce (held by the killed NF): %u\n", nfs);
                else
                        CHECK(nfs == 0, "after quiesce no frame is left DPDK-owned (%u)", nfs);
                {
                        unsigned nf_s[2] = { 0, 0 }, acc[2];
                        for (uint32_t f = 0; f < ZC_NFR; f++) if (S->state[f] == S_NF) nf_s[f >= ZC_HALF]++;
                        for (int i = 0; i < 2; i++)
                                acc[i] = rte_mempool_avail_count(POOL[i]) + (i ? fq1 : fq0) + nf_s[i];
                        if (kill_at)
                                printf("  per-slice accounting with NF leftovers: A %u/%u, B %u/%u\n", acc[0], ZC_HALF,
                                       acc[1], ZC_HALF);
                        else
                                CHECK(acc[0] == ZC_HALF && acc[1] == ZC_HALF,
                                      "per-slice conservation: pool A %u + posted %u = %u, pool B %u + posted %u = %u",
                                      rte_mempool_avail_count(POOL[0]), fq0, acc[0], rte_mempool_avail_count(POOL[1]),
                                      fq1, acc[1]);
                }
        }
        /* Teardown: close sockets (kernel drops its references), return posted frames, reclaim NF leftovers. */
        xsk_socket__delete(P[second].xsk);
        xsk_socket__delete(P[first].xsk);
        xsk_umem__delete(umem);
        for (uint32_t f = 0; f < ZC_NFR; f++) {
                uint8_t st = S->state[f];
                if (st == S_FQ0 || st == S_FQ1) free_frame(f, st);
                else if (st == S_NF) { /* leaked by a dead NF: reset the header and reclaim */
                        struct rte_mbuf *m = S->frame_mbuf[f];
                        rte_mbuf_refcnt_set(m, 1);
                        rte_mbuf_ext_refcnt_set(m->shinfo, 1);
                        m->nb_segs = 1;
                        m->next = NULL;
                        free_frame(f, S_NF);
                }
        }
        {
                static struct rte_mbuf *all[ZC_HALF];
                static uint8_t seen[ZC_NFR];
                unsigned dup = 0;
                for (int i = 0; i < 2; i++) {
                        unsigned n;
                        rte_mempool_cache_flush(rte_mempool_default_cache(POOL[i], rte_lcore_id()), POOL[i]);
                        for (n = 0; n < ZC_HALF && rte_mempool_get(POOL[i], (void **)&all[n]) == 0; n++)
                                if (seen[zc_frame_of_mbuf(S, all[n])]++) dup++;
                        rte_mempool_put_bulk(POOL[i], (void **)all, n);
                }
                for (uint32_t f = 0; f < ZC_NFR; f++) missing += !seen[f];
                if (kill_at && missing) { /* reclaim, then drain again */
                        for (uint32_t f = 0; f < ZC_NFR; f++)
                                if (!seen[f]) {
                                        struct rte_mbuf *m = S->frame_mbuf[f];
                                        rte_mbuf_refcnt_set(m, 1);
                                        rte_mbuf_ext_refcnt_set(m->shinfo, 1);
                                        m->nb_segs = 1;
                                        m->next = NULL;
                                        rte_mempool_put(m->pool, m);
                                }
                        memset(seen, 0, sizeof seen);
                        for (int i = 0; i < 2; i++) {
                                unsigned n;
                                rte_mempool_cache_flush(rte_mempool_default_cache(POOL[i], rte_lcore_id()), POOL[i]);
                                for (n = 0; n < ZC_HALF && rte_mempool_get(POOL[i], (void **)&all[n]) == 0; n++)
                                        if (seen[zc_frame_of_mbuf(S, all[n])]++) dup++;
                                rte_mempool_put_bulk(POOL[i], (void **)all, n);
                        }
                        printf("  reclaimed %lu frames that were in no pool (NF killed mid-free)\n", missing);
                        missing = 0;
                        for (uint32_t f = 0; f < ZC_NFR; f++) missing += !seen[f];
                }
                if (kill_at)
                        printf("  NF-kill recovery: reclaimed %lu frames left DPDK-owned by the dead NF; %lu frames "
                               "missing from both pools after reclaim\n", leaked_nf, missing);
                if (kill_at) printf("  NF was killed %u times\n", kills);
                CHECK(!dup && missing == 0,
                      "final drain: every frame back in its home pool exactly once (missing %lu, duplicate %u)",
                      missing, dup);
        }
        CHECK(rte_atomic64_read(&S->violations) == 0, "zero illegal ownership transitions (%ld)%s%s",
              (long)rte_atomic64_read(&S->violations), rte_atomic64_read(&S->violations) ? ": first: " : "",
              S->first_violation);
        printf("RESULT: %s (%d failed checks)\n", fails ? "FAIL" : "PASS", fails);
        return fails != 0;
}
