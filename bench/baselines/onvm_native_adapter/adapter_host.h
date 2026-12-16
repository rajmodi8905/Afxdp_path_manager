/* SPDX-License-Identifier: BSD-3-Clause
 *
 * ONVM-side per-packet logic of the P4 adapter host, shared by the ONVM NF
 * (onvm_native_adapter_nf.c) and the NIC-free tests (test_adapter.c), so the
 * tests exercise exactly the code the NF runs.
 *
 * One host runs, on the mbuf it already owns and without copying:
 *   [optional] the stock benchmark NF's ONVM hop (amma_onvm_l2fwd.c, same
 *              statements), used when native stages are fused into the
 *              preceding ONVM NF;
 *   then 1..N XPM native stages through xpm_native_adapter.h;
 *   then the forwarding step: to the next ONVM service, or out of a port
 *   after XPM's own egress Ethernet reflection.
 */
#ifndef ONVM_NATIVE_ADAPTER_HOST_H
#define ONVM_NATIVE_ADAPTER_HOST_H

#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <unistd.h>

#include <rte_mbuf.h>
#include <rte_mempool.h>

#include "bench_packet.h"
#include "xpm_native_adapter.h"

#define ADAPTER_MAX_STAGES 8

enum adapter_forward {
        ADAPTER_FORWARD_UNSET = 0,
        ADAPTER_FORWARD_TO_NF,
        ADAPTER_FORWARD_OUT,
};

enum adapter_decision {
        ADAPTER_DECISION_DROP = 0,
        ADAPTER_DECISION_TO_NF,
        ADAPTER_DECISION_OUT,
};

struct adapter_host {
        enum adapter_forward mode;
        uint32_t destination;
        bool onvm_hop;
        unsigned stage_count;
        struct xpm_native_stage *stages[ADAPTER_MAX_STAGES];
        const struct rte_mempool *pool;   /* the UMEM-registered pool */
        /* Single-writer counters (the NF thread). */
        uint64_t packets;
        uint64_t onvm_benchmark_packets;
        uint64_t onvm_hop_failures;
        uint64_t unsupported_mbuf;        /* multi-segment or non-contiguous */
        uint64_t foreign_pool;            /* would be copied by PMD 20.05 TX */
        uint64_t native_drops;
        uint64_t to_nf;
        uint64_t out;
};

/* The DPDK 20.05 AF_XDP PMD registers [get_base_addr(pool), +populated_size *
 * calc_obj_size) as its UMEM (rte_eth_af_xdp.c xdp_umem_configure()). */
static inline int
adapter_pool_region(const struct rte_mempool *pool, uintptr_t *base,
                    uint64_t *length) {
        const struct rte_mempool_memhdr *memhdr;
        uintptr_t page = (uintptr_t)getpagesize();

        if (!pool || pool->nb_mem_chunks != 1)
                return -1;
        memhdr = STAILQ_FIRST(&pool->mem_list);
        if (!memhdr)
                return -1;
        *base = (uintptr_t)memhdr->addr & ~(page - 1);
        *length = (uint64_t)pool->populated_size *
                  rte_mempool_calc_obj_size(pool->elt_size, pool->flags, NULL);
        return 0;
}

/* amma_onvm_l2fwd.c is_benchmark_packet() + onvm_bench_increment_hop(). */
static inline int
adapter_onvm_hop(struct adapter_host *host, struct rte_mbuf *pkt) {
        uint8_t *data;
        uint16_t ether_type;

        if (pkt->pkt_len < 14u + BENCH_HDR_SIZE || pkt->data_len < 14u + BENCH_HDR_SIZE)
                return 0;
        data = rte_pktmbuf_mtod(pkt, uint8_t *);
        memcpy(&ether_type, data + 12, sizeof(ether_type));
        if (ntohs(ether_type) != BENCH_ETHERTYPE)
                return 0;
        host->onvm_benchmark_packets++;
        {
                struct bench_hdr *header;
                uint32_t magic;

                header = (struct bench_hdr *)(void *)(data + 14);
                memcpy(&magic, &header->magic, sizeof(magic));
                if (ntohl(magic) != BENCH_MAGIC)
                        return 0;
                if (bench_hdr_increment_hop(header) != 0) {
                        host->onvm_hop_failures++;
                        return -1;
                }
        }
        return 0;
}

static inline enum adapter_decision
adapter_host_process(struct adapter_host *host, struct rte_mbuf *pkt) {
        uint8_t *data;
        uint32_t len;
        unsigned i;

        host->packets++;
        if (host->onvm_hop && adapter_onvm_hop(host, pkt) != 0)
                return ADAPTER_DECISION_DROP;
        /* In-place processing needs the whole frame in one buffer. */
        if (pkt->nb_segs != 1 || pkt->data_len != pkt->pkt_len) {
                host->unsupported_mbuf++;
                return ADAPTER_DECISION_DROP;
        }
        if (pkt->pool != host->pool)
                host->foreign_pool++;
        data = rte_pktmbuf_mtod(pkt, uint8_t *);
        len = pkt->data_len;
        for (i = 0; i < host->stage_count; i++) {
                enum xpm_native_verdict verdict =
                        xpm_native_stage_process(host->stages[i], data, len);
                if (verdict == XPM_NATIVE_NEXT)
                        continue;
                if (verdict == XPM_NATIVE_OUT && host->mode == ADAPTER_FORWARD_OUT)
                        break;  /* early egress: skip the remaining stages */
                host->native_drops++;
                return ADAPTER_DECISION_DROP;
        }
        if (host->mode == ADAPTER_FORWARD_TO_NF) {
                host->to_nf++;
                return ADAPTER_DECISION_TO_NF;
        }
        (void)xpm_native_reflect(data, len);
        host->out++;
        return ADAPTER_DECISION_OUT;
}

/* Benchmark frames seen by the host's first hop (ONVM hop if fused). */
static inline uint64_t
adapter_host_benchmark_packets(const struct adapter_host *host) {
        struct xpm_native_stage_stats stats;

        if (host->onvm_hop || !host->stage_count)
                return host->onvm_benchmark_packets;
        xpm_native_stage_stats(host->stages[0], &stats);
        return stats.benchmark_packets;
}

static inline uint64_t
adapter_host_hop_failures(const struct adapter_host *host) {
        struct xpm_native_stage_stats stats;
        uint64_t failures = host->onvm_hop_failures;
        unsigned i;

        for (i = 0; i < host->stage_count; i++) {
                xpm_native_stage_stats(host->stages[i], &stats);
                failures += stats.hop_failures;
        }
        return failures;
}

#endif /* ONVM_NATIVE_ADAPTER_HOST_H */
