#ifndef AMMA_ONVM_BENCH_PACKET_H
#define AMMA_ONVM_BENCH_PACKET_H

#include <string.h>

#include <rte_mbuf.h>

#include "bench_packet.h"

/* Increment only the reserved benchmark header. Normal traffic is untouched.
 * Benchmark frames must be contiguous through the header; returning without
 * mutation makes the receiver reject a bypass instead of hiding it. */
static inline int
onvm_bench_increment_hop(struct rte_mbuf *pkt)
{
    const uint32_t required = 14u + BENCH_HDR_SIZE;
    uint8_t *data;
    uint16_t ether_type;
    uint32_t magic;
    struct bench_hdr *header;

    if (!pkt || pkt->pkt_len < required || pkt->data_len < required)
        return 0;
    data = rte_pktmbuf_mtod(pkt, uint8_t *);
    memcpy(&ether_type, data + 12, sizeof(ether_type));
    if (ntohs(ether_type) != BENCH_ETHERTYPE)
        return 0;
    header = (struct bench_hdr *)(void *)(data + 14);
    memcpy(&magic, &header->magic, sizeof(magic));
    if (ntohl(magic) != BENCH_MAGIC)
        return 0;
    return bench_hdr_increment_hop(header);
}

#endif /* AMMA_ONVM_BENCH_PACKET_H */
