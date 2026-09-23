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
 * onvm_afxdp_pkt_helper.h — packet helpers used by the combined datapath.
 ********************************************************************/

#ifndef _ONVM_AFXDP_PKT_HELPER_H_
#define _ONVM_AFXDP_PKT_HELPER_H_

#include "onvm_afxdp_types.h"
#include <linux/if_ether.h>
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

#endif /* _ONVM_AFXDP_PKT_HELPER_H_ */
