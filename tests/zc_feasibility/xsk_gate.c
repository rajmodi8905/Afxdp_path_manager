/*
 * G0.2 / G0.3 hardware gate (needs root, the 4 paper NICs idle).
 *  G0.2: xsk_umem__create over a DPDK memzone; zero-copy bind on both DUT ports; RX lands in that memory.
 *  G0.3: Slice-A frame transmitted on port-1 socket and Slice-B frame on port-0 socket (shared UMEM),
 *        completion on the transmitting socket's CQ, frame observed on the generator side.
 */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <errno.h>
#include <poll.h>
#include <arpa/inet.h>
#include <net/if.h>
#include <sys/socket.h>
#include <linux/if_packet.h>
#include <linux/if_ether.h>
#include <linux/if_link.h>
#include <linux/if_xdp.h>
#include <xdp/xsk.h>
#include <rte_eal.h>
#include <rte_memzone.h>
#include <rte_lcore.h>

#define NFR 4096u
#define FSZ 4096u
#define HALF (NFR / 2)
#define ETYPE 0x88B5
#define LEN 128u
static const char *DUT[2] = { "enp129s0f0np0", "enp129s0f1np1" };
static const char *GEN[2] = { "enp193s0f0np0", "enp193s0f1np1" };
static uint8_t dutmac[2][6], genmac[2][6];
static uint8_t *umem_va;
static int fails;
#define CHECK(c, ...) do { if (c) printf("  ok   " __VA_ARGS__); else { printf("  FAIL " __VA_ARGS__); fails++; } printf("%s", c ? "\n" : "\n"); } while (0)

struct port { struct xsk_socket *xsk; struct xsk_ring_cons rx, cq; struct xsk_ring_prod tx, fq; struct xsk_ring_cons *cqp; struct xsk_ring_prod *fqp; };

static int getmac(const char *ifn, uint8_t *mac) {
        char p[128]; FILE *f; unsigned m[6];
        snprintf(p, sizeof p, "/sys/class/net/%s/address", ifn);
        f = fopen(p, "r"); if (!f) return -1;
        if (fscanf(f, "%x:%x:%x:%x:%x:%x", &m[0], &m[1], &m[2], &m[3], &m[4], &m[5]) != 6) { fclose(f); return -1; }
        fclose(f); for (int i = 0; i < 6; i++) mac[i] = m[i]; return 0;
}
static int rawsock(const char *ifn) {
        int s = socket(AF_PACKET, SOCK_RAW, htons(ETYPE));
        struct sockaddr_ll sll = { .sll_family = AF_PACKET, .sll_protocol = htons(ETYPE), .sll_ifindex = if_nametoindex(ifn) };
        struct timeval tv = { 2, 0 };
        if (s < 0 || bind(s, (void *)&sll, sizeof sll)) return -1;
        setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv);
        return s;
}
static void mkframe(uint8_t *p, const uint8_t *dst, const uint8_t *src, uint8_t tag, uint8_t cookie) {
        memset(p, 0, LEN); memcpy(p, dst, 6); memcpy(p + 6, src, 6);
        p[12] = ETYPE >> 8; p[13] = ETYPE & 0xff; p[14] = tag; memset(p + 15, cookie, LEN - 15);
}
/* wait for a frame with tag on raw socket */
static int expect_raw(int s, uint8_t tag, uint8_t cookie) {
        uint8_t b[2048];
        for (int i = 0; i < 20; i++) {
                ssize_t n = recv(s, b, sizeof b, 0);
                if (n < 0) return 0;
                if (n >= (ssize_t)LEN && b[14] == tag && b[20] == cookie) return 1;
        }
        return 0;
}
static void fill(struct port *p, uint32_t first, uint32_t n) {
        uint32_t idx;
        if (xsk_ring_prod__reserve(p->fqp, n, &idx) != n) { printf("  fill reserve failed\n"); fails++; return; }
        for (uint32_t i = 0; i < n; i++) *xsk_ring_prod__fill_addr(p->fqp, idx + i) = (uint64_t)(first + i) * FSZ;
        xsk_ring_prod__submit(p->fqp, n);
}
static int open_port(struct port *p, int i, struct xsk_umem *umem, bool shared, uint16_t bind, struct xsk_ring_prod *ufq, struct xsk_ring_cons *ucq) {
        struct xsk_socket_config c = { .rx_size = 2048, .tx_size = 2048, .libbpf_flags = 0,
                .xdp_flags = XDP_FLAGS_DRV_MODE, .bind_flags = bind };
        int r;
        if (shared) r = xsk_socket__create_shared(&p->xsk, DUT[i], 0, umem, &p->rx, &p->tx, &p->fq, &p->cq, &c);
        else r = xsk_socket__create(&p->xsk, DUT[i], 0, umem, &p->rx, &p->tx, &c);
        if (!r) { if (shared) { p->cqp = &p->cq; p->fqp = &p->fq; } else { p->cqp = ucq; p->fqp = ufq; } }
        return r;
}
static int rx_one(struct port *p, uint8_t tag, uint8_t cookie, uint64_t *addr_out) {
        struct pollfd pf = { .fd = xsk_socket__fd(p->xsk), .events = POLLIN };
        for (int t = 0; t < 20; t++) {
                uint32_t idx, n = xsk_ring_cons__peek(&p->rx, 8, &idx);
                for (uint32_t i = 0; i < n; i++) {
                        const struct xdp_desc *d = xsk_ring_cons__rx_desc(&p->rx, idx + i);
                        uint8_t *b = umem_va + xsk_umem__add_offset_to_addr(d->addr);
                        if (d->len >= LEN && b[14] == tag && b[20] == cookie) { *addr_out = d->addr; xsk_ring_cons__release(&p->rx, n); return 1; }
                }
                if (n) xsk_ring_cons__release(&p->rx, n);
                poll(&pf, 1, 200);
        }
        return 0;
}
static void dump_stats(struct port *p, const char *tag) {
        struct xdp_statistics st; socklen_t l = sizeof st;
        if (!getsockopt(xsk_socket__fd(p->xsk), SOL_XDP, XDP_STATISTICS, &st, &l))
                printf("    %s xdp_stats: rx_dropped=%llu rx_invalid=%llu tx_invalid=%llu rx_ring_full=%llu fill_empty=%llu tx_ring_empty=%llu\n",
                       tag, (unsigned long long)st.rx_dropped, (unsigned long long)st.rx_invalid_descs, (unsigned long long)st.tx_invalid_descs,
                       (unsigned long long)st.rx_ring_full, (unsigned long long)st.rx_fill_ring_empty_descs, (unsigned long long)st.tx_ring_empty_descs);
}
static int tx_frame(struct port *p, uint64_t addr, uint32_t len) {
        uint32_t idx, cidx; int found = 0, shown = 0;
        if (xsk_ring_prod__reserve(&p->tx, 1, &idx) != 1) return 0;
        struct xdp_desc *d = xsk_ring_prod__tx_desc(&p->tx, idx); d->addr = addr; d->len = len;
        xsk_ring_prod__submit(&p->tx, 1);
        sendto(xsk_socket__fd(p->xsk), NULL, 0, MSG_DONTWAIT, NULL, 0);
        for (int t = 0; t < 200; t++) {
                uint32_t n = xsk_ring_cons__peek(p->cqp, 8, &cidx);
                for (uint32_t i = 0; i < n; i++) {
                        uint64_t c = *xsk_ring_cons__comp_addr(p->cqp, cidx + i);
                        if (shown++ < 3) printf("    cq entry 0x%llx (expected 0x%llx), n=%u\n", (unsigned long long)c, (unsigned long long)addr, n);
                        if (c == addr) found = 1;
                }
                if (n) xsk_ring_cons__release(p->cqp, n);
                if (found) return 1;
                usleep(10000); sendto(xsk_socket__fd(p->xsk), NULL, 0, MSG_DONTWAIT, NULL, 0);
        }
        return 0;
}

static int run(uint16_t bind, const char *mode) {
        struct xsk_umem *umem; struct xsk_umem_config uc = { .fill_size = 2048, .comp_size = 2048, .frame_size = FSZ, .frame_headroom = 0, .flags = 0 };
        struct xsk_ring_prod ufq; struct xsk_ring_cons ucq; struct port P[2]; int rc;
        int gr[2]; uint64_t a;
        printf("== mode %s ==\n", mode);
        memset(P, 0, sizeof P);
        rc = xsk_umem__create(&umem, umem_va, (uint64_t)NFR * FSZ, &ufq, &ucq, &uc);
        CHECK(rc == 0, "G0.2 xsk_umem__create over DPDK memzone (rc=%d %s)", rc, rc ? strerror(-rc) : "");
        if (rc) return 1;
        int first = getenv("ZC_FIRST") ? atoi(getenv("ZC_FIRST")) & 1 : 0, second = 1 - first;
        printf("  first socket (owns umem fq/cq) = port%d, shared socket = port%d\n", first, second);
        rc = open_port(&P[first], first, umem, false, bind, &ufq, &ucq);
        CHECK(rc == 0, "G0.2 bind %s port%d (%s) rc=%d %s", mode, first, DUT[first], rc, rc ? strerror(-rc) : "");
        if (rc) { xsk_umem__delete(umem); return 1; }
        rc = open_port(&P[second], second, umem, true, bind, NULL, NULL);
        CHECK(rc == 0, "G0.2 bind %s port%d shared UMEM (%s) rc=%d %s", mode, second, DUT[second], rc, rc ? strerror(-rc) : "");
        if (rc) { xsk_socket__delete(P[first].xsk); xsk_umem__delete(umem); return 1; }
        gr[0] = rawsock(GEN[0]); gr[1] = rawsock(GEN[1]);
        if (gr[0] < 0 || gr[1] < 0) { printf("  FAIL raw sockets\n"); fails++; goto out; }
        fill(&P[0], 0, 64); fill(&P[1], HALF, 64);
        sleep(1);
        for (int i = 0; i < 2; i++) { /* RX: generator -> DUT, lands in memzone frame of that port's slice */
                uint8_t fr[LEN]; struct sockaddr_ll sll = { .sll_family = AF_PACKET, .sll_ifindex = if_nametoindex(GEN[i]), .sll_halen = 6 };
                int s = socket(AF_PACKET, SOCK_RAW, htons(ETYPE)); mkframe(fr, dutmac[i], genmac[i], 0x10 + i, 0x70 + i);
                memcpy(sll.sll_addr, dutmac[i], 6);
                for (int k = 0; k < 4; k++) sendto(s, fr, LEN, 0, (void *)&sll, sizeof sll);
                close(s);
                int ok = rx_one(&P[i], 0x10 + i, 0x70 + i, &a);
                CHECK(ok, "G0.2 RX on port%d: frame arrived in memzone UMEM at addr 0x%llx (%s slice)", i, ok ? (unsigned long long)a : 0ull,
                      ok ? ((a / FSZ < HALF) == (i == 0) ? "own" : "WRONG") : "-");
        }
        /* G0.3: baseline same-slice, then cross-slice */
        struct { int tx_port; uint32_t frame; const char *what; } T[] = {
                { 0, 100, "SliceA frame on port0 (home)" }, { 1, HALF + 100, "SliceB frame on port1 (home)" },
                { 1, 101, "SliceA frame on port1 (CROSS)" }, { 0, HALF + 101, "SliceB frame on port0 (CROSS)" } };
        for (unsigned t = 0; t < 4; t++) {
                int p = T[t].tx_port; uint64_t addr = (uint64_t)T[t].frame * FSZ;
                mkframe(umem_va + addr, genmac[p], dutmac[p], 0x20 + t, 0x90 + t);
                int r2 = tx_frame(&P[p], addr, LEN);
                dump_stats(&P[p], "after-tx");
                int seen = expect_raw(gr[p], 0x20 + t, 0x90 + t);
                CHECK(r2 == 1 && seen, "G0.3 %s: CQ completion on tx socket=%d, observed on generator=%d", T[t].what, r2, seen);
        }
out:
        for (int i = 0; i < 2; i++) if (gr[i] >= 0) close(gr[i]);
        xsk_socket__delete(P[second].xsk); xsk_socket__delete(P[first].xsk); xsk_umem__delete(umem);
        return 0;
}

int main(int argc, char **argv) {
        const struct rte_memzone *mz;
        if (rte_eal_init(argc, argv) < 0) return 2;
        for (int i = 0; i < 2; i++) if (getmac(DUT[i], dutmac[i]) || getmac(GEN[i], genmac[i])) { fprintf(stderr, "mac lookup\n"); return 2; }
        mz = rte_memzone_reserve_aligned("zc_umem_hw", (size_t)NFR * FSZ, rte_socket_id(), RTE_MEMZONE_2MB, 2u << 20);
        if (!mz) { fprintf(stderr, "memzone\n"); return 2; }
        umem_va = mz->addr; memset(umem_va, 0, mz->len);
        printf("UMEM memzone %p len %zu socket %d\n", mz->addr, mz->len, mz->socket_id);
        run(XDP_ZEROCOPY, "ZEROCOPY");
        if (fails) { sleep(3); printf("-- retry in COPY mode to separate 'UMEM rejected' from 'zero-copy unsupported' --\n"); int f0 = fails; run(XDP_COPY, "COPY"); printf("copy-mode extra fails: %d\n", fails - f0); }
        printf(fails ? "GATE RESULT: FAIL (%d)\n" : "GATE RESULT: PASS\n", fails);
        rte_eal_cleanup();
        return fails != 0;
}
