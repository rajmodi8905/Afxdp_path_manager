/*********************************************************************
 *                     openNetVM
 *              https://sdnfv.github.io
 *
 *   BSD LICENSE
 *
 *   Copyright(c)
 *            2015-2019 George Washington University
 *            2015-2019 University of California Riverside
 *   All rights reserved.
 *
 * onvm_afxdp_pkt_helper.h — packet data access helpers for native AF_XDP NFs.
 *
 * Provides inline functions to access raw packet bytes and protocol
 * headers from an afxdp_pkt_holder.  Mirrors onvm_pkt_helper.h from
 * the DPDK NF library.
 ********************************************************************/

#ifndef _ONVM_AFXDP_PKT_HELPER_H_
#define _ONVM_AFXDP_PKT_HELPER_H_

#include "onvm_afxdp_types.h"
#include <linux/if_ether.h>
#include <netinet/ip.h>
#include <netinet/tcp.h>
#include <netinet/udp.h>
#include <arpa/inet.h>
#include <string.h>

/* Both paper-profile chains return egress on the same physical interface on
 * which a frame arrived. Swap L2 endpoints exactly once before AF_XDP TX so
 * the frame is addressed back to its source. Leaving the DUT destination MAC
 * unchanged makes mlx5 e-switch devices hairpin the frame into the same vport
 * indefinitely instead of transmitting it to the generator. */
static inline bool
afxdp_reflect_eth_frame(void *packet, uint32_t length) {
        struct ethhdr *eth;
        uint8_t original_destination[ETH_ALEN];

        if (!packet || length < sizeof(struct ethhdr))
                return false;
        eth = packet;
        memcpy(original_destination, eth->h_dest, ETH_ALEN);
        memcpy(eth->h_dest, eth->h_source, ETH_ALEN);
        memcpy(eth->h_source, original_destination, ETH_ALEN);
        return true;
}

/* Return a pointer to the start of the raw packet data. */
static inline void *
afxdp_pkt_data(struct afxdp_pkt_holder *h, struct afxdp_nf *nf) {
        return (uint8_t *)nf->packet_buffer + h->desc.umem_addr;
}

/* Return the Ethernet header, or NULL if packet is too short. */
static inline struct ethhdr *
afxdp_pkt_eth_hdr(struct afxdp_pkt_holder *h, struct afxdp_nf *nf) {
        if (h->desc.len < sizeof(struct ethhdr))
                return NULL;
        return (struct ethhdr *)afxdp_pkt_data(h, nf);
}

/* Return the IPv4 header, or NULL if not an IPv4 packet. */
static inline struct iphdr *
afxdp_pkt_ipv4_hdr(struct afxdp_pkt_holder *h, struct afxdp_nf *nf) {
        struct ethhdr *eth = afxdp_pkt_eth_hdr(h, nf);
        struct iphdr *ip;
        uint32_t available;
        uint32_t ihl_bytes;
        if (!eth || ntohs(eth->h_proto) != ETH_P_IP)
                return NULL;
        if (h->desc.len < sizeof(struct ethhdr) + sizeof(struct iphdr))
                return NULL;
        ip = (struct iphdr *)(eth + 1);
        if (ip->version != 4 || ip->ihl < 5)
                return NULL;
        ihl_bytes = (uint32_t)ip->ihl * 4U;
        available = h->desc.len - sizeof(struct ethhdr);
        if (ihl_bytes > available || ntohs(ip->tot_len) < ihl_bytes ||
            ntohs(ip->tot_len) > available)
                return NULL;
        return ip;
}

/* Return the TCP header, or NULL if not a TCP packet. */
static inline struct tcphdr *
afxdp_pkt_tcp_hdr(struct afxdp_pkt_holder *h, struct afxdp_nf *nf) {
        struct iphdr *ip = afxdp_pkt_ipv4_hdr(h, nf);
        struct tcphdr *tcp;
        uint32_t ip_len;
        uint32_t ihl_bytes;
        if (!ip || ip->protocol != IPPROTO_TCP)
                return NULL;
        if ((ntohs(ip->frag_off) & 0x1fffU) != 0)
                return NULL;
        ip_len = ntohs(ip->tot_len);
        ihl_bytes = (uint32_t)ip->ihl * 4U;
        if (ip_len - ihl_bytes < sizeof(struct tcphdr))
                return NULL;
        tcp = (struct tcphdr *)((uint8_t *)ip + ihl_bytes);
        if (tcp->doff < 5 || (uint32_t)tcp->doff * 4U > ip_len - ihl_bytes)
                return NULL;
        return tcp;
}

/* Return the UDP header, or NULL if not a UDP packet. */
static inline struct udphdr *
afxdp_pkt_udp_hdr(struct afxdp_pkt_holder *h, struct afxdp_nf *nf) {
        struct iphdr *ip = afxdp_pkt_ipv4_hdr(h, nf);
        struct udphdr *udp;
        uint32_t ip_len;
        uint32_t ihl_bytes;
        if (!ip || ip->protocol != IPPROTO_UDP)
                return NULL;
        if ((ntohs(ip->frag_off) & 0x1fffU) != 0)
                return NULL;
        ip_len = ntohs(ip->tot_len);
        ihl_bytes = (uint32_t)ip->ihl * 4U;
        if (ip_len - ihl_bytes < sizeof(struct udphdr))
                return NULL;
        udp = (struct udphdr *)((uint8_t *)ip + ihl_bytes);
        if (ntohs(udp->len) < sizeof(struct udphdr) ||
            ntohs(udp->len) > ip_len - ihl_bytes)
                return NULL;
        return udp;
}

#endif /* _ONVM_AFXDP_PKT_HELPER_H_ */
