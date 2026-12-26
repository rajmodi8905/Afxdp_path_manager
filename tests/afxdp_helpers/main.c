/* SPDX-License-Identifier: BSD-3-Clause */
#include <assert.h>
#include <string.h>

#include "onvm_afxdp_pkt_helper.h"

int
main(void) {
        uint8_t packet[128] = { 0 };
        struct ethhdr *eth = (struct ethhdr *)packet;
        struct afxdp_socket_info slice = { 0 };
        const uint8_t destination[ETH_ALEN] = { 0, 1, 2, 3, 4, 5 };
        const uint8_t source[ETH_ALEN] = { 6, 7, 8, 9, 10, 11 };


        memcpy(eth->h_dest, destination, ETH_ALEN);
        memcpy(eth->h_source, source, ETH_ALEN);
        assert(!afxdp_reflect_eth_frame(packet, sizeof(struct ethhdr) - 1));
        assert(memcmp(eth->h_dest, destination, ETH_ALEN) == 0);
        assert(memcmp(eth->h_source, source, ETH_ALEN) == 0);
        assert(afxdp_reflect_eth_frame(packet, sizeof(struct ethhdr)));
        assert(memcmp(eth->h_dest, source, ETH_ALEN) == 0);
        assert(memcmp(eth->h_source, destination, ETH_ALEN) == 0);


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
