#include <assert.h>
#include <string.h>

#include "onvm_afxdp_pkt_helper.h"

int
main(void) {
        uint8_t packet[128] = { 0 };
        struct afxdp_pkt_holder holder = { 0 };
        struct afxdp_nf nf = { 0 };
        struct ethhdr *eth = (struct ethhdr *)packet;
        struct iphdr *ip = (struct iphdr *)(eth + 1);
        struct tcphdr *tcp;
        struct afxdp_socket_info slice = { 0 };
        const uint8_t destination[ETH_ALEN] = { 0, 1, 2, 3, 4, 5 };
        const uint8_t source[ETH_ALEN] = { 6, 7, 8, 9, 10, 11 };

        nf.packet_buffer = packet;
        holder.desc.umem_addr = 0;
        holder.desc.len = sizeof(struct ethhdr) + sizeof(struct iphdr) +
                          sizeof(struct tcphdr);
        eth->h_proto = htons(ETH_P_IP);
        ip->version = 4;
        ip->ihl = 5;
        ip->protocol = IPPROTO_TCP;
        ip->tot_len = htons(sizeof(struct iphdr) + sizeof(struct tcphdr));
        tcp = (struct tcphdr *)((uint8_t *)ip + sizeof(*ip));
        tcp->doff = 5;
        assert(afxdp_pkt_tcp_hdr(&holder, &nf) == tcp);

        memcpy(eth->h_dest, destination, ETH_ALEN);
        memcpy(eth->h_source, source, ETH_ALEN);
        assert(!afxdp_reflect_eth_frame(packet, sizeof(struct ethhdr) - 1));
        assert(memcmp(eth->h_dest, destination, ETH_ALEN) == 0);
        assert(memcmp(eth->h_source, source, ETH_ALEN) == 0);
        assert(afxdp_reflect_eth_frame(packet, sizeof(struct ethhdr)));
        assert(memcmp(eth->h_dest, source, ETH_ALEN) == 0);
        assert(memcmp(eth->h_source, destination, ETH_ALEN) == 0);

        ip->ihl = 4;
        assert(afxdp_pkt_ipv4_hdr(&holder, &nf) == NULL);
        ip->ihl = 5;
        holder.desc.len--;
        assert(afxdp_pkt_tcp_hdr(&holder, &nf) == NULL);

        slice.slice_byte_start = (uint64_t)AFXDP_SLICE_B_START *
                                 AFXDP_FRAME_SIZE;
        slice.slice_byte_end = AFXDP_UMEM_TOTAL_BYTES;
        assert(afxdp_frame_belongs_to_slice(&slice, slice.slice_byte_start));
        assert(!afxdp_frame_belongs_to_slice(&slice,
                                              slice.slice_byte_start -
                                              AFXDP_FRAME_SIZE));
        assert(!afxdp_frame_belongs_to_slice(&slice,
                                              slice.slice_byte_start + 1));
        assert(!afxdp_frame_belongs_to_slice(&slice, AFXDP_UMEM_TOTAL_BYTES));
        return 0;
}
