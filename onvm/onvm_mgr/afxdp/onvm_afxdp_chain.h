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
 *   Redistribution and use in source and binary forms, with or without
 *   modification, are permitted provided that the following conditions
 *   are met:
 *
 *     * Redistributions of source code must retain the above copyright
 *       notice, this list of conditions and the following disclaimer.
 *     * Redistributions in binary form must reproduce the above copyright
 *       notice, this list of conditions and the following disclaimer in
 *       the documentation and/or other materials provided with the
 *       distribution.
 *     * The name of the author may not be used to endorse or promote
 *       products derived from this software without specific prior
 *       written permission.
 *
 *   THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
 *   "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
 *   LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
 *   A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
 *   OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
 *   SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
 *   LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
 *   DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
 *   THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
 *   (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
 *   OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
 *
 ********************************************************************/

/******************************************************************************

                           onvm_afxdp_chain.h

    Chain management API for AF_XDP NF chaining.

    Provides initialization, per-batch forwarding through the NF chain,
    and teardown of all chaining resources (rings, holder pool, NF state).

******************************************************************************/

#ifndef _ONVM_AFXDP_CHAIN_H_
#define _ONVM_AFXDP_CHAIN_H_

#include "onvm_afxdp_types.h"

/******************************** Holder Pool *********************************/

/** Allocate up to count packet holders with one rte_ring dequeue. */
uint32_t
afxdp_holder_alloc_burst(struct afxdp_chain_ctx *chain,
                         struct afxdp_pkt_holder **holders,
                         uint32_t count);

/** Return a holder batch with one rte_ring enqueue. */
uint32_t
afxdp_holder_free_burst(struct afxdp_chain_ctx *chain,
                        struct afxdp_pkt_holder **holders,
                        uint32_t count);

/**
 * Return a UMEM frame to the socket free-list.
 * Defined in onvm_afxdp.c; declared here so the chain module
 * can reclaim UMEM frames when dropping packets.
 */
void
afxdp_free_umem_frame(struct afxdp_socket_info *xsk, uint64_t frame);

/******************************** Chain API ************************************/

/**
 * Print per-NF statistics.
 */
void
afxdp_chain_print_stats(const struct afxdp_chain_ctx *chain);

/**
 * Tear down all chaining resources.
 *
 * Frees all rings, the holder pool, and the chain context itself.
 * Sets *chain_ptr to NULL.
 *
 * @param chain_ptr
 *   Pointer to the chain pointer to tear down (e.g., &ctx->chain).
 */
void
afxdp_chain_teardown(struct afxdp_chain_ctx **chain_ptr);

/**
 * Initialize an NF chain from a comma-separated NF type spec string.
 *
 * Tokenizes the spec, validates each native NF type, and creates the
 * rte_ring-backed chain used by the combined experiment.
 *
 * @param ctx
 *   Manager context.
 * @param spec
 *   Comma-separated NF type names.
 * @param out_chain
 *   Output pointer — the newly created chain context is stored here.
 * @param xsk
 *   Back-reference to the XSK socket.
 * @param label
 *   Human-readable label for stats display.
 * @return
 *   0 on success, negative errno on failure.
 */
int
afxdp_chain_init_from_spec(struct afxdp_manager_ctx *ctx, const char *spec,
                           struct afxdp_chain_ctx **out_chain,
                           struct afxdp_socket_info *xsk,
                           const char *label);

#endif /* _ONVM_AFXDP_CHAIN_H_ */
