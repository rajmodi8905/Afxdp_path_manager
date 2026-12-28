/* SPDX-License-Identifier: BSD-3-Clause
 *
 * NIC-free functional tests of the P4 adapter on synthetic mbufs, using the
 * real DPDK 20.05 EAL/mempool (no hugepages, no PCI, no root) and the exact
 * per-packet code of the ONVM host (adapter_host.h) and of the XPM side
 * (xpm_native_adapter.c with XPM's unmodified registry and simple_forward).
 *
 * The packet pool gets the geometry the ONVM-over-AF_XDP baseline gives its
 * pool (bench/baselines/onvm_af_xdp/initialization.c): one page-aligned 4 KiB
 * object per page, one memory chunk.
 */
#include <assert.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include <rte_cycles.h>
#include <rte_eal.h>
#include <rte_ether.h>
#include <rte_mbuf.h>
#include <rte_memzone.h>
#include <rte_mempool.h>

#include "adapter_host.h"

int test_probe_register(void);
void test_probe_set_action(uint8_t action);
void test_probe_last(uint64_t *addr, uint32_t *len, uint8_t *chain_index,
                     uint16_t *position, uint64_t *count, int *setup_calls, int *teardown_calls);

#define CHECK(condition) do { \
        if (!(condition)) { \
                fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #condition); \
                exit(1); \
        } \
} while (0)

static unsigned tests;
#define PASS(name) do { tests++; printf("ok %u - %s\n", tests, name); } while (0)

static const uint8_t dut_mac[6] = {0x02, 0, 0, 0, 0, 0x01};
static const uint8_t gen_mac[6] = {0x02, 0, 0, 0, 0, 0x02};

static struct rte_mempool *
page_pool(const char *name, unsigned count) {
        const size_t page = (size_t)getpagesize();
        struct rte_mempool_objsz size;
        unsigned element = sizeof(struct rte_mbuf) + RTE_PKTMBUF_HEADROOM + 2048;
        unsigned flags = MEMPOOL_F_NO_SPREAD;
        struct rte_pktmbuf_pool_private private = {0};
        const struct rte_memzone *zone;
        struct rte_mempool *pool;
        char zone_name[RTE_MEMZONE_NAMESIZE];

        CHECK(rte_mempool_calc_obj_size(element, flags, &size) <= page);
        pool = rte_mempool_create_empty(name, count, (unsigned)(page - size.header_size - size.trailer_size),
                                        0, sizeof(struct rte_pktmbuf_pool_private), SOCKET_ID_ANY, flags);
        CHECK(pool);
        CHECK(rte_mempool_calc_obj_size(pool->elt_size, pool->flags, NULL) == page);
        CHECK(rte_mempool_set_ops_byname(pool, "ring_mp_mc", NULL) == 0);
        private.mbuf_data_room_size = (uint16_t)(pool->elt_size - sizeof(struct rte_mbuf));
        rte_pktmbuf_pool_init(pool, &private);
        snprintf(zone_name, sizeof(zone_name), "%s_pg", name);
        zone = rte_memzone_reserve_aligned(zone_name, (size_t)count * page, SOCKET_ID_ANY, 0, page);
        CHECK(zone);
        CHECK(rte_mempool_populate_virt(pool, zone->addr, zone->len, page, NULL, NULL) == (int)count);
        rte_mempool_obj_iter(pool, rte_pktmbuf_init, NULL);
        return pool;
}

static struct rte_mbuf *
bench_packet(struct rte_mempool *pool, uint16_t frame, uint16_t ether_type, uint32_t magic,
             uint16_t hops, uint16_t path) {
        struct rte_mbuf *m = rte_pktmbuf_alloc(pool);
        uint8_t *data;
        struct bench_hdr *header;
        uint16_t i;

        CHECK(m);
        data = (uint8_t *)rte_pktmbuf_append(m, frame);
        CHECK(data);
        for (i = 0; i < frame; i++)
                data[i] = (uint8_t)(i * 7 + 3);
        memcpy(data, dut_mac, 6);
        memcpy(data + 6, gen_mac, 6);
        ether_type = htons(ether_type);
        memcpy(data + 12, &ether_type, 2);
        if (frame >= 14 + BENCH_HDR_SIZE) {
                header = (struct bench_hdr *)(void *)(data + 14);
                bench_hdr_init(header, 77, path, 123456789);
                header->magic = htonl(magic);
                header->hop_count = htons(hops);
        }
        return m;
}

static uint16_t
hops_of(struct rte_mbuf *m) {
        return bench_hdr_hops((const struct bench_hdr *)(rte_pktmbuf_mtod(m, uint8_t *) + 14));
}

static void
host_init(struct adapter_host *host, const char *spec, bool onvm_hop, enum adapter_forward mode,
          uint32_t destination, struct rte_mempool *pool) {
        uintptr_t base;
        uint64_t length;
        char copy[128];
        char *save = NULL;

        memset(host, 0, sizeof(*host));
        host->mode = mode;
        host->destination = destination;
        host->onvm_hop = onvm_hop;
        host->pool = pool;
        CHECK(adapter_pool_region(pool, &base, &length) == 0);
        snprintf(copy, sizeof(copy), "%s", spec);
        for (char *t = strtok_r(copy, ",", &save); t; t = strtok_r(NULL, ",", &save)) {
                host->stages[host->stage_count] =
                        xpm_native_stage_open(t, (uint16_t)host->stage_count, base, length);
                CHECK(host->stages[host->stage_count]);
                host->stage_count++;
        }
}

static void
host_close(struct adapter_host *host) {
        for (unsigned i = 0; i < host->stage_count; i++)
                xpm_native_stage_close(host->stages[i]);
}

/* Stock benchmark NF step (amma_onvm_l2fwd) through the same host code. */
static enum adapter_decision
onvm_stage(struct rte_mbuf *m, struct rte_mempool *pool, enum adapter_forward mode) {
        struct adapter_host host;
        enum adapter_decision decision;
        host_init(&host, "", true, mode, mode == ADAPTER_FORWARD_OUT ? 1 : 2, pool);
        decision = adapter_host_process(&host, m);
        return decision;
}

int
main(int argc, char **argv) {
        char prefix[64];
        char *eal[] = {argv[0], "--no-huge", "-m", "256", "--no-pci", "--no-shconf",
                       "--iova-mode=va", "-l", "0", "--log-level=3", prefix, NULL};
        struct rte_mempool *pool, *foreign;
        uintptr_t base;
        uint64_t length;
        unsigned avail_before;
        (void)argc;

        snprintf(prefix, sizeof(prefix), "--file-prefix=p4_adapter_test_%d", (int)getpid());
        CHECK(rte_eal_init((int)(sizeof(eal) / sizeof(eal[0])) - 1, eal) >= 0);
        pool = page_pool("MProc_pktmbuf_pool", 1024);
        foreign = page_pool("foreign_pool", 64);
        CHECK(adapter_pool_region(pool, &base, &length) == 0);
        CHECK(xpm_native_register_builtin(base) == 0);
        CHECK(xpm_native_register_builtin(base) == 0);  /* idempotent */
        CHECK(test_probe_register() == 0);

        /* 1. Region: the AF_XDP PMD's UMEM over this pool. */
        CHECK(adapter_pool_region(pool, &base, &length) == 0);
        CHECK(base % (uintptr_t)getpagesize() == 0);
        CHECK(length == (uint64_t)pool->populated_size * (uint64_t)getpagesize());
        PASS("pool is one page-aligned registrable region of populated_size * 4 KiB");
        avail_before = rte_mempool_avail_count(pool);

        /* 2. One stage, benchmark frame: one hop, NEXT, no copy, bytes intact. */
        {
                struct adapter_host host;
                struct rte_mbuf *m = bench_packet(pool, 60, BENCH_ETHERTYPE, BENCH_MAGIC, 2, 13);
                uint8_t before[60];
                uint8_t *data = rte_pktmbuf_mtod(m, uint8_t *);
                void *buf = m->buf_addr;
                struct xpm_native_stage_stats stats;

                memcpy(before, data, sizeof(before));
                host_init(&host, "simple_forward", false, ADAPTER_FORWARD_TO_NF, 4, pool);
                CHECK(adapter_host_process(&host, m) == ADAPTER_DECISION_TO_NF);
                CHECK(hops_of(m) == 3);
                CHECK(m->buf_addr == buf && rte_pktmbuf_mtod(m, uint8_t *) == data);
                before[14 + 8] = 0; before[14 + 9] = 3;   /* the hop field, big endian */
                CHECK(memcmp(before, data, sizeof(before)) == 0);
                xpm_native_stage_stats(host.stages[0], &stats);
                CHECK(stats.packets == 1 && stats.benchmark_packets == 1 && stats.hop_failures == 0);
                CHECK(stats.verdict[XPM_NATIVE_NEXT] == 1 && host.to_nf == 1 && host.unsupported_mbuf == 0);
                CHECK(host.foreign_pool == 0);
                host_close(&host);
                rte_pktmbuf_free(m);
        }
        PASS("simple_forward stage: one hop, NEXT, same buffer, only the hop field changes");

        /* 3-5. Frames XPM's hop accounting leaves untouched. */
        {
                struct { uint16_t frame, ether_type; uint32_t magic; const char *name; } cases[] = {
                        {60, 0x0800, BENCH_MAGIC, "non-benchmark EtherType"},
                        {60, BENCH_ETHERTYPE, 0xdeadbeef, "wrong magic"},
                        {33, BENCH_ETHERTYPE, BENCH_MAGIC, "frame shorter than Ethernet + bench header"},
                };
                for (unsigned c = 0; c < 3; c++) {
                        struct adapter_host host;
                        struct rte_mbuf *m = bench_packet(pool, cases[c].frame, cases[c].ether_type,
                                                          cases[c].magic, 5, 13);
                        uint8_t before[64];
                        struct xpm_native_stage_stats stats;
                        memcpy(before, rte_pktmbuf_mtod(m, uint8_t *), cases[c].frame);
                        host_init(&host, "simple_forward", false, ADAPTER_FORWARD_TO_NF, 4, pool);
                        CHECK(adapter_host_process(&host, m) == ADAPTER_DECISION_TO_NF);
                        CHECK(memcmp(before, rte_pktmbuf_mtod(m, uint8_t *), cases[c].frame) == 0);
                        xpm_native_stage_stats(host.stages[0], &stats);
                        CHECK(stats.benchmark_packets == 0 && stats.verdict[XPM_NATIVE_NEXT] == 1);
                        host_close(&host);
                        rte_pktmbuf_free(m);
                        PASS(cases[c].name);
                }
        }

        /* 6. Saturated hop counter: XPM drops; the counter is not wrapped. */
        {
                struct adapter_host host;
                struct rte_mbuf *m = bench_packet(pool, 60, BENCH_ETHERTYPE, BENCH_MAGIC, UINT16_MAX, 13);
                struct xpm_native_stage_stats stats;
                host_init(&host, "simple_forward,simple_forward", false, ADAPTER_FORWARD_OUT, 1, pool);
                CHECK(adapter_host_process(&host, m) == ADAPTER_DECISION_DROP);
                CHECK(hops_of(m) == UINT16_MAX);
                xpm_native_stage_stats(host.stages[0], &stats);
                CHECK(stats.hop_failures == 1 && stats.verdict[XPM_NATIVE_DROP] == 1);
                xpm_native_stage_stats(host.stages[1], &stats);
                CHECK(stats.packets == 0);                     /* later stage not run */
                CHECK(host.native_drops == 1 && adapter_host_hop_failures(&host) == 1);
                host_close(&host);
                rte_pktmbuf_free(m);
        }
        PASS("saturated hop counter drops at the first native stage, no wrap");

        /* 7. Any registered XPM native NF: the holder carries the UMEM offset. */
        {
                struct adapter_host host;
                struct rte_mbuf *m = bench_packet(pool, 128, BENCH_ETHERTYPE, BENCH_MAGIC, 0, 13);
                uint64_t addr, count;
                uint32_t len;
                uint8_t index;
                uint16_t position;
                int setups, teardowns;
                uint64_t pmd_addr, pmd_offset;

                host_init(&host, "simple_forward,test_probe", false, ADAPTER_FORWARD_TO_NF, 4, pool);
                test_probe_last(&addr, &len, &index, &position, &count, &setups, &teardowns);
                CHECK(setups == 1 && teardowns == 0);
                CHECK(adapter_host_process(&host, m) == ADAPTER_DECISION_TO_NF);
                test_probe_last(&addr, &len, &index, &position, &count, &setups, &teardowns);
                /* PMD 20.05 af_xdp_tx_zc(): desc->addr = addr | offset << 48 with
                 * addr = mbuf - umem->buffer - header_size and
                 * offset = mtod - mbuf + header_size. Its byte offset is addr+offset. */
                pmd_addr = (uint64_t)(uintptr_t)m - base - pool->header_size;
                pmd_offset = rte_pktmbuf_mtod(m, uint64_t) - (uint64_t)(uintptr_t)m + pool->header_size;
                CHECK(addr == pmd_addr + pmd_offset);
                CHECK(addr + len <= length && len == 128);
                CHECK(index == 1 && position == 1 && count == 1);
                CHECK(hops_of(m) == 2);              /* both stages counted their hop */
                host_close(&host);
                test_probe_last(&addr, &len, &index, &position, &count, &setups, &teardowns);
                CHECK(teardowns == 1);
                rte_pktmbuf_free(m);
        }
        PASS("registered native NF sees XPM's holder: UMEM offset equals the PMD's TX address");

        /* 8. Verdicts from a native function. */
        {
                struct adapter_host host;
                struct rte_mbuf *m = bench_packet(pool, 60, BENCH_ETHERTYPE, BENCH_MAGIC, 0, 13);
                host_init(&host, "test_probe,simple_forward", false, ADAPTER_FORWARD_OUT, 1, pool);
                test_probe_set_action(XPM_NATIVE_OUT);
                CHECK(adapter_host_process(&host, m) == ADAPTER_DECISION_OUT);
                CHECK(hops_of(m) == 1);              /* early egress skips stage 2 */
                host_close(&host);
                host_init(&host, "test_probe", false, ADAPTER_FORWARD_TO_NF, 4, pool);
                CHECK(adapter_host_process(&host, m) == ADAPTER_DECISION_DROP);  /* OUT not allowed mid-chain */
                host_close(&host);
                host_init(&host, "test_probe", false, ADAPTER_FORWARD_TO_NF, 4, pool);
                test_probe_set_action(0);            /* DROP */
                CHECK(adapter_host_process(&host, m) == ADAPTER_DECISION_DROP && host.native_drops == 1);
                host_close(&host);
                test_probe_set_action(1);
                rte_pktmbuf_free(m);
        }
        PASS("native verdicts: OUT egresses early, DROP drops, OUT mid-chain drops");

        /* 9. The two P4 chains end to end, against the generator's check. */
        {
                struct rte_mbuf *a = bench_packet(pool, 1514, BENCH_ETHERTYPE, BENCH_MAGIC, 0, 13);
                struct rte_mbuf *b = bench_packet(pool, 1514, BENCH_ETHERTYPE, BENCH_MAGIC, 0, 14);
                struct adapter_host nf3, nf4, fused;
                uint8_t *data;

                /* Dedicated: ONVM NF1 -> ONVM NF2 -> adapter NF3 -> adapter NF4 -> port 1. */
                CHECK(onvm_stage(a, pool, ADAPTER_FORWARD_TO_NF) == ADAPTER_DECISION_TO_NF);
                CHECK(onvm_stage(a, pool, ADAPTER_FORWARD_TO_NF) == ADAPTER_DECISION_TO_NF);
                host_init(&nf3, "simple_forward", false, ADAPTER_FORWARD_TO_NF, 4, pool);
                host_init(&nf4, "simple_forward", false, ADAPTER_FORWARD_OUT, 1, pool);
                CHECK(adapter_host_process(&nf3, a) == ADAPTER_DECISION_TO_NF);
                CHECK(adapter_host_process(&nf4, a) == ADAPTER_DECISION_OUT);
                data = rte_pktmbuf_mtod(a, uint8_t *);
                CHECK(bench_hdr_validate((const struct bench_hdr *)(data + 14), 13, 4) == BENCH_HDR_OK);
                CHECK(memcmp(data, gen_mac, 6) == 0 && memcmp(data + 6, dut_mac, 6) == 0);
                /* Fused: ONVM NF1 -> ONVM NF2 (+ two native stages) -> port 1. */
                CHECK(onvm_stage(b, pool, ADAPTER_FORWARD_TO_NF) == ADAPTER_DECISION_TO_NF);
                host_init(&fused, "simple_forward,simple_forward", true, ADAPTER_FORWARD_OUT, 1, pool);
                CHECK(adapter_host_process(&fused, b) == ADAPTER_DECISION_OUT);
                data = rte_pktmbuf_mtod(b, uint8_t *);
                CHECK(bench_hdr_validate((const struct bench_hdr *)(data + 14), 14, 4) == BENCH_HDR_OK);
                CHECK(memcmp(data, gen_mac, 6) == 0 && memcmp(data + 6, dut_mac, 6) == 0);
                CHECK(fused.onvm_benchmark_packets == 1 && adapter_host_benchmark_packets(&fused) == 1);
                CHECK(a->pool == pool && b->pool == pool);   /* PMD TX zero-copy condition */
                host_close(&nf3); host_close(&nf4); host_close(&fused);
                rte_pktmbuf_free(a);
                rte_pktmbuf_free(b);
        }
        PASS("dedicated and fused chains: 4 hops, one MAC reflection, 1514-byte frames, pool kept");

        /* 10. Multi-segment mbufs are refused before any native stage. */
        {
                struct adapter_host host;
                struct rte_mbuf *m = bench_packet(pool, 60, BENCH_ETHERTYPE, BENCH_MAGIC, 0, 13);
                struct rte_mbuf *tail = rte_pktmbuf_alloc(pool);
                struct xpm_native_stage_stats stats;
                CHECK(tail && rte_pktmbuf_append(tail, 10));
                CHECK(rte_pktmbuf_chain(m, tail) == 0);
                host_init(&host, "simple_forward", false, ADAPTER_FORWARD_TO_NF, 4, pool);
                CHECK(adapter_host_process(&host, m) == ADAPTER_DECISION_DROP);
                xpm_native_stage_stats(host.stages[0], &stats);
                CHECK(host.unsupported_mbuf == 1 && stats.packets == 0 && hops_of(m) == 0);
                host_close(&host);
                rte_pktmbuf_free(m);
        }
        PASS("multi-segment mbuf: refused, no stage runs, no copy");

        /* 11. A frame outside the registered region cannot be a UMEM frame. */
        {
                struct adapter_host host;
                struct rte_mbuf *m = bench_packet(foreign, 60, BENCH_ETHERTYPE, BENCH_MAGIC, 0, 13);
                struct xpm_native_stage_stats stats;
                host_init(&host, "simple_forward", false, ADAPTER_FORWARD_OUT, 1, pool);
                CHECK(adapter_host_process(&host, m) == ADAPTER_DECISION_DROP);
                xpm_native_stage_stats(host.stages[0], &stats);
                CHECK(host.foreign_pool == 1 && stats.outside_umem == 1 && hops_of(m) == 0);
                host_close(&host);
                rte_pktmbuf_free(m);
        }
        PASS("foreign-pool frame: counted, refused (would be copied by PMD TX), untouched");

        /* 12. The adapter allocates and frees nothing: pool conserved. */
        CHECK(rte_mempool_avail_count(pool) == avail_before);
        {
                struct adapter_host host;
                struct rte_mbuf *burst[256];
                unsigned during;
                host_init(&host, "simple_forward,simple_forward", true, ADAPTER_FORWARD_OUT, 1, pool);
                for (unsigned i = 0; i < 256; i++)
                        burst[i] = bench_packet(pool, 64, BENCH_ETHERTYPE, BENCH_MAGIC, 0, 14);
                during = rte_mempool_avail_count(pool);
                for (unsigned i = 0; i < 256; i++)
                        CHECK(adapter_host_process(&host, burst[i]) == ADAPTER_DECISION_OUT);
                CHECK(rte_mempool_avail_count(pool) == during);
                for (unsigned i = 0; i < 256; i++)
                        rte_pktmbuf_free(burst[i]);
                host_close(&host);
        }
        CHECK(rte_mempool_avail_count(pool) == avail_before);
        PASS("packet pool conserved: the adapter allocates and frees no mbuf");

        /* 13. Two fused flow_monitor stages count three IPv4/UDP frames of two
         * flows and one other frame, and forward them unchanged. Each stage
         * prints its record on close; build.sh checks both records. */
        {
                struct adapter_host host;
                uint8_t before[1514];
                host_init(&host, "flow_monitor,flow_monitor", false, ADAPTER_FORWARD_TO_NF, 4, pool);
                for (unsigned i = 0; i < 4; i++) {
                        struct rte_mbuf *m = bench_packet(pool, 1514, i < 3 ? 0x0800 : 0x0806, 0, 0, 0);
                        uint8_t *data = rte_pktmbuf_mtod(m, uint8_t *);
                        data[14] = 0x45;                      /* IPv4, 20-byte header */
                        data[14 + 9] = 17;                    /* UDP */
                        memset(data + 14 + 12, 1, 12);        /* addresses, ports */
                        data[14 + 20] = (uint8_t)(i == 2);    /* a second flow */
                        memcpy(before, data, sizeof(before));
                        CHECK(adapter_host_process(&host, m) == ADAPTER_DECISION_TO_NF);
                        CHECK(memcmp(before, data, sizeof(before)) == 0);
                        rte_pktmbuf_free(m);
                }
                CHECK(host.to_nf == 4 && host.native_drops == 0 && adapter_host_hop_failures(&host) == 0);
                host_close(&host);
        }
        CHECK(rte_mempool_avail_count(pool) == avail_before);
        PASS("flow_monitor stages: frames unchanged, records printed on close");

        /* 14. Added work: only the native NF at the configured position waits. */
        {
                struct adapter_host host;
                struct rte_mbuf *m = bench_packet(pool, 64, 0x0800, 0, 0, 0);
                uint64_t cycles[2];
                CHECK(setenv("AFXDP_NF_SPIN_NS", "20000", 1) == 0);
                for (unsigned position = 0; position < 2; position++) {
                        CHECK(setenv("AFXDP_NF_SPIN_INDEX", position ? "0" : "1", 1) == 0);
                        host_init(&host, "simple_forward", false, ADAPTER_FORWARD_TO_NF, 4, pool);
                        cycles[position] = rte_rdtsc_precise();
                        for (unsigned i = 0; i < 100; i++)
                                (void)adapter_host_process(&host, m);
                        cycles[position] = rte_rdtsc_precise() - cycles[position];
                        host_close(&host);
                }
                CHECK(unsetenv("AFXDP_NF_SPIN_NS") == 0 && unsetenv("AFXDP_NF_SPIN_INDEX") == 0);
                rte_pktmbuf_free(m);
                CHECK(cycles[1] >= rte_get_tsc_hz() / 1000 * 19 / 10);  /* 100 x 20 us, 5% tolerance */
                CHECK(cycles[0] < rte_get_tsc_hz() / 1000);
        }
        PASS("added work waits only at the configured position");

        /* Micro-measurement (reported, not asserted): host cost per packet. */
        {
                struct adapter_host host;
                struct rte_mbuf *m = bench_packet(pool, 64, BENCH_ETHERTYPE, BENCH_MAGIC, 0, 14);
                const unsigned rounds = 2000000;
                uint64_t start, cycles;
                for (unsigned stages = 1; stages <= 2; stages++) {
                        host_init(&host, stages == 1 ? "simple_forward" : "simple_forward,simple_forward",
                                  false, ADAPTER_FORWARD_TO_NF, 4, pool);
                        start = rte_rdtsc_precise();
                        for (unsigned i = 0; i < rounds; i++) {
                                struct bench_hdr *h = (struct bench_hdr *)(rte_pktmbuf_mtod(m, uint8_t *) + 14);
                                h->hop_count = 0;
                                (void)adapter_host_process(&host, m);
                        }
                        cycles = rte_rdtsc_precise() - start;
                        printf("# host with %u native stage(s): %.1f TSC cycles/packet (tsc %.2f GHz)\n",
                               stages, (double)cycles / rounds, rte_get_tsc_hz() / 1e9);
                        host_close(&host);
                }
                rte_pktmbuf_free(m);
        }
        printf("1..%u\nALL %u ADAPTER TESTS PASSED\n", tests, tests);
        return 0;
}
