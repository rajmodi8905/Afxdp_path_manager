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

                           onvm_afxdp_chain.c

    NF chain management implementation for AF_XDP.

    Handles the pre-allocated holder pool, per-NF rte_rings, registered
    function tables, and chain resource teardown.

******************************************************************************/

#include "onvm_afxdp_chain.h"
#include "onvm_afxdp_nf_registry.h"

#include <string.h>
#include <inttypes.h>

#include <rte_ring.h>

_Static_assert(sizeof(struct afxdp_pkt_holder) == AFXDP_HOLDER_ELEMENT_SIZE,
               "AFXDP_HOLDER_ELEMENT_SIZE must match sizeof(struct afxdp_pkt_holder)");

/******************************* Holder Pool **********************************/

uint32_t
afxdp_holder_alloc_burst(struct afxdp_chain_ctx *chain,
                         struct afxdp_pkt_holder **holders,
                         uint32_t count) {
        if (count == 0)
                return 0;
        return rte_ring_dequeue_burst(
                (struct rte_ring *)chain->holder_free_ring,
                (void **)holders, count, NULL);
}

uint32_t
afxdp_holder_free_burst(struct afxdp_chain_ctx *chain,
                        struct afxdp_pkt_holder **holders,
                        uint32_t count) {
        uint32_t enqueued;

        if (count == 0)
                return 0;
        enqueued = rte_ring_enqueue_burst(
                (struct rte_ring *)chain->holder_free_ring,
                (void **)holders, count, NULL);

        if (enqueued != count) {
                AFXDP_LOG_ERR("holder pool overflow in chain '%s': returned "
                              "%u of %u", chain->label, enqueued, count);
#ifdef AFXDP_VALIDATION
                assert(enqueued == count);
#endif
        }
        return enqueued;
}

/******************************* Chain Init ************************************/

static int
afxdp_chain_init(struct afxdp_manager_ctx *ctx, uint16_t num_nfs,
                 struct afxdp_chain_ctx **out_chain,
                 struct afxdp_socket_info *xsk,
                 const char *label) {
        struct afxdp_chain_ctx *chain;
        uint16_t i;

        if (num_nfs == 0 || num_nfs > AFXDP_MAX_CHAIN_LENGTH) {
                AFXDP_LOG_ERR("Chain init: invalid num_nfs %u (max %d)",
                              num_nfs, AFXDP_MAX_CHAIN_LENGTH);
                return -EINVAL;
        }

        /* Allocate the chain context */
        chain = (struct afxdp_chain_ctx *)calloc(1, sizeof(*chain));
        if (!chain) {
                AFXDP_LOG_ERR("Chain init: failed to allocate chain context");
                return -ENOMEM;
        }

        strncpy(chain->label, label ? label : "Default", sizeof(chain->label) - 1);
        chain->chain_length = num_nfs;
        chain->xsk = xsk;

        /* Embed the holder pool after UMEM; heap allocation is only an
         * initialization fallback when no preallocated packet buffer exists. */
        chain->holder_pool_size = xsk && xsk->slice_frame_count
                ? xsk->slice_frame_count : AFXDP_PKT_HOLDER_POOL_SIZE;
        if (ctx->packet_buffer) {
                chain->holder_pool = (struct afxdp_pkt_holder *)(
                        (uint8_t *)ctx->packet_buffer + AFXDP_UMEM_TOTAL_BYTES);
                chain->holder_pool_embedded = true;
                memset(chain->holder_pool, 0,
                       chain->holder_pool_size *
                       sizeof(struct afxdp_pkt_holder));
        } else {
                chain->holder_pool = calloc(
                        chain->holder_pool_size,
                        sizeof(struct afxdp_pkt_holder));
                if (!chain->holder_pool) {
                        AFXDP_LOG_ERR("Chain init: failed to allocate holder pool");
                        free(chain);
                        return -ENOMEM;
                }
        }

        /* RX allocates holders; RX/NF/TX error paths return them. */
        {
                uint32_t ring_sz = chain->holder_pool_size * 2;
                char ring_name[64];

                snprintf(ring_name, sizeof(ring_name),
                         "%.32s_holder_free", chain->label);
                chain->holder_free_ring = rte_ring_create(
                        ring_name, ring_sz, rte_socket_id(), RING_F_SC_DEQ);
                if (!chain->holder_free_ring) {
                        AFXDP_LOG_ERR("Chain init: failed to create holder free ring");
                        if (!chain->holder_pool_embedded)
                                free(chain->holder_pool);
                        free(chain);
                        return -ENOMEM;
                }
                for (uint32_t j = 0; j < chain->holder_pool_size; j++) {
                        if (rte_ring_enqueue(
                                    (struct rte_ring *)chain->holder_free_ring,
                                    &chain->holder_pool[j]) != 0) {
                                AFXDP_LOG_ERR("failed to seed holder pool");
                                rte_ring_free((struct rte_ring *)
                                              chain->holder_free_ring);
                                if (!chain->holder_pool_embedded)
                                        free(chain->holder_pool);
                                free(chain);
                                return -ENOMEM;
                        }
                }
        }
        AFXDP_LOG_INFO("Chain [%s]: holder pool %s (%u holders, %lu bytes each)",
                       chain->label,
                       chain->holder_pool_embedded
                               ? "embedded in UMEM buffer" : "heap-allocated",
                       chain->holder_pool_size,
                       (unsigned long)sizeof(struct afxdp_pkt_holder));

        /* ---- Create per-NF rings and register callbacks ---- */
        for (i = 0; i < num_nfs; i++) {
                struct afxdp_nf *nf = &chain->nfs[i];
                char ring_name[64];

                nf->nf_id = i;
                nf->chain_position = i;
                nf->active = true;

                /* One NF executes endpoint-direct. Multi-NF RX rings are
                 * MP/SC because both the preceding native stage and the O2A
                 * importer may inject holders. TX remains SP/SC. */
                if (num_nfs == 1) {
                        nf->rx_ring = NULL;
                        nf->tx_ring = NULL;
                        goto nf_ready;
                }

                snprintf(ring_name, sizeof(ring_name),
                         "%.32s_nf%u_rx", chain->label, i);
                nf->rx_ring = rte_ring_create(
                        ring_name, AFXDP_NF_RING_SIZE, rte_socket_id(),
                        RING_F_SC_DEQ);
                if (!nf->rx_ring) {
                        AFXDP_LOG_ERR(
                                "Chain init: rte_ring_create RX failed for NF %u",
                                i);
                        goto fail_rings;
                }

                snprintf(ring_name, sizeof(ring_name),
                         "%.32s_nf%u_tx", chain->label, i);
                nf->tx_ring = rte_ring_create(
                        ring_name, AFXDP_NF_RING_SIZE, rte_socket_id(),
                        RING_F_SP_ENQ | RING_F_SC_DEQ);
                if (!nf->tx_ring) {
                        AFXDP_LOG_ERR(
                                "Chain init: rte_ring_create TX failed for NF %u",
                                i);
                        rte_ring_free((struct rte_ring *)nf->rx_ring);
                        nf->rx_ring = NULL;
                        goto fail_rings;
                }

nf_ready:
                chain->chain_order[i] = i;
                memset(&nf->stats, 0, sizeof(nf->stats));

                AFXDP_LOG_INFO("Chain: NF %u initialized", i);
        }

        *out_chain = chain;

        AFXDP_LOG_INFO("========================================");
        AFXDP_LOG_INFO("  NF Chain [%s] Initialized: %u NFs",
                       chain->label, num_nfs);
        if (num_nfs == 1) {
                AFXDP_LOG_INFO(
                        "  Topology: AF_XDP RX -> holder -> NF 0 -> AF_XDP TX");
                AFXDP_LOG_INFO(
                        "  NF transport rings: none (no NF-to-NF boundary)");
        } else {
                AFXDP_LOG_INFO(
                        "  Topology: AF_XDP RX -> NF RX/TX rte_rings -> "
                        "manager routing -> AF_XDP TX");
                AFXDP_LOG_INFO("  Ring backend: DPDK rte_ring");
                AFXDP_LOG_INFO("  Ring size: %d  Burst: %d",
                               AFXDP_NF_RING_SIZE, AFXDP_NF_RING_BURST);
        }
        AFXDP_LOG_INFO("========================================");

        return 0;

fail_rings:
        /* Clean up any rings already created. */
        for (uint16_t j = 0; j < i; j++) {
                if (chain->nfs[j].rx_ring)
                        rte_ring_free(
                                (struct rte_ring *)chain->nfs[j].rx_ring);
                if (chain->nfs[j].tx_ring)
                        rte_ring_free(
                                (struct rte_ring *)chain->nfs[j].tx_ring);
        }
        if (chain->holder_free_ring)
                rte_ring_free((struct rte_ring *)chain->holder_free_ring);
        if (!chain->holder_pool_embedded && chain->holder_pool)
                free(chain->holder_pool);
        free(chain);
        return -ENOMEM;
}

/******************************* Chain Stats ***********************************/

void
afxdp_chain_print_stats(const struct afxdp_chain_ctx *chain) {
        uint16_t i;
        unsigned holder_free = chain->holder_free_ring
                ? rte_ring_count((const struct rte_ring *)chain->holder_free_ring)
                : 0;

        printf("\n--- %s NF Chain Statistics ---\n",
               chain->label[0] ? chain->label : "Default");
        printf("  Holder pool: free %u / %u\n", holder_free,
               chain->holder_pool_size);
        printf("{\"native_chain\":\"%s\",\"ready\":true,"
               "\"holder_free\":%u,\"holder_capacity\":%u}\n",
               chain->label[0] ? chain->label : "Default",
               holder_free, chain->holder_pool_size);
        for (i = 0; i < chain->chain_length; i++) {
                const struct afxdp_nf *nf = &chain->nfs[i];
                unsigned rx_depth = 0;
                unsigned tx_depth = 0;
                if (!nf->active)
                        continue;
                if (nf->rx_ring)
                        rx_depth = rte_ring_count(
                                (const struct rte_ring *)nf->rx_ring);
                if (nf->tx_ring)
                        tx_depth = rte_ring_count(
                                (const struct rte_ring *)nf->tx_ring);
                printf("  NF %u: RX %" PRIu64 " pkts (%" PRIu64 " B)  "
                       "TX %" PRIu64 " pkts (%" PRIu64 " B)  "
                       "Dropped %" PRIu64 "  Benchmark %" PRIu64
                       " hop failures %" PRIu64 "\n",
                       nf->nf_id,
                       AFXDP_COUNTER_LOAD(&nf->stats, rx_packets),
                       AFXDP_COUNTER_LOAD(&nf->stats, rx_bytes),
                       AFXDP_COUNTER_LOAD(&nf->stats, tx_packets),
                       AFXDP_COUNTER_LOAD(&nf->stats, tx_bytes),
                       AFXDP_COUNTER_LOAD(&nf->stats, dropped),
                       AFXDP_COUNTER_LOAD(&nf->stats, benchmark_packets),
                       AFXDP_COUNTER_LOAD(&nf->stats,
                                          benchmark_hop_failures));
                printf("{\"native_nf\":%u,\"ready\":true,"
                       "\"rx_packets\":%" PRIu64 ",\"rx_bytes\":%" PRIu64 ","
                       "\"tx_packets\":%" PRIu64 ",\"tx_bytes\":%" PRIu64 ","
                       "\"drops\":%" PRIu64 ","
                       "\"benchmark_packets\":%" PRIu64 ","
                       "\"benchmark_hop_failures\":%" PRIu64 ","
                       "\"rx_ring_full\":%" PRIu64 ","
                       "\"tx_ring_full\":%" PRIu64 ","
                       "\"rx_ring_high_water\":%" PRIu64 ","
                       "\"tx_ring_high_water\":%" PRIu64 ","
                       "\"rx_bursts\":%" PRIu64 ","
                       "\"tx_bursts\":%" PRIu64 ","
                       "\"rx_ring_depth\":%u,\"tx_ring_depth\":%u}\n",
                       nf->nf_id,
                       AFXDP_COUNTER_LOAD(&nf->stats, rx_packets),
                       AFXDP_COUNTER_LOAD(&nf->stats, rx_bytes),
                       AFXDP_COUNTER_LOAD(&nf->stats, tx_packets),
                       AFXDP_COUNTER_LOAD(&nf->stats, tx_bytes),
                       AFXDP_COUNTER_LOAD(&nf->stats, dropped),
                       AFXDP_COUNTER_LOAD(&nf->stats, benchmark_packets),
                       AFXDP_COUNTER_LOAD(&nf->stats,
                                          benchmark_hop_failures),
                       AFXDP_COUNTER_LOAD(&nf->stats, rx_ring_full),
                       AFXDP_COUNTER_LOAD(&nf->stats, tx_ring_full),
                       AFXDP_COUNTER_LOAD(&nf->stats, rx_ring_high_water),
                       AFXDP_COUNTER_LOAD(&nf->stats, tx_ring_high_water),
                       AFXDP_COUNTER_LOAD(&nf->stats, rx_bursts),
                       AFXDP_COUNTER_LOAD(&nf->stats, tx_bursts),
                       rx_depth, tx_depth);
        }
        printf("---\n\n");
}

/******************************* Chain Teardown ********************************/

void
afxdp_chain_teardown(struct afxdp_chain_ctx **chain_ptr) {
        struct afxdp_chain_ctx *chain = *chain_ptr;
        uint16_t i;

        if (!chain)
                return;

        AFXDP_LOG_INFO("Tearing down NF chain [%s]...", chain->label);

        /* Print final chain stats */
        afxdp_chain_print_stats(chain);

        /* Drain holder pointers and release their UMEM frames. */
        for (i = 0; i < chain->chain_length; i++) {
                struct afxdp_nf *nf = &chain->nfs[i];
                struct afxdp_pkt_holder *holder;

                if (nf->rx_ring) {
                        while (rte_ring_dequeue(
                                       (struct rte_ring *)nf->rx_ring,
                                       (void **)&holder) == 0) {
                                afxdp_free_umem_frame(
                                        chain->xsk, holder->desc.umem_addr);
                                (void)afxdp_holder_free_burst(
                                        chain, &holder, 1);
                        }
                        rte_ring_free((struct rte_ring *)nf->rx_ring);
                        nf->rx_ring = NULL;
                }
                if (nf->tx_ring) {
                        while (rte_ring_dequeue(
                                       (struct rte_ring *)nf->tx_ring,
                                       (void **)&holder) == 0) {
                                afxdp_free_umem_frame(
                                        chain->xsk, holder->desc.umem_addr);
                                (void)afxdp_holder_free_burst(
                                        chain, &holder, 1);
                        }
                        rte_ring_free((struct rte_ring *)nf->tx_ring);
                        nf->tx_ring = NULL;
                }
                nf->active = false;
        }

        /* Free holder pool */
        if (chain->holder_free_ring) {
                rte_ring_free((struct rte_ring *)chain->holder_free_ring);
                chain->holder_free_ring = NULL;
        }
        if (chain->holder_pool && !chain->holder_pool_embedded) {
                free(chain->holder_pool);
        }
        chain->holder_pool = NULL;

        free(chain);
        *chain_ptr = NULL;

        AFXDP_LOG_INFO("NF chain teardown complete");
}

/******************************* Spec-Based Init *******************************/

int
afxdp_chain_init_from_spec(struct afxdp_manager_ctx *ctx, const char *spec,
                           struct afxdp_chain_ctx **out_chain,
                           struct afxdp_socket_info *xsk,
                           const char *label) {
        char buf[512];
        char *tokens[AFXDP_MAX_CHAIN_LENGTH];
        uint16_t num_nfs = 0;
        int ret;

        /* Tokenize the comma-separated spec */
        strncpy(buf, spec, sizeof(buf) - 1);
        buf[sizeof(buf) - 1] = '\0';

        char *saveptr = NULL;
        char *tok = strtok_r(buf, ",", &saveptr);
        while (tok && num_nfs < AFXDP_MAX_CHAIN_LENGTH) {
                /* Trim leading whitespace */
                while (*tok == ' ') tok++;
                tokens[num_nfs++] = tok;
                tok = strtok_r(NULL, ",", &saveptr);
        }

        if (num_nfs == 0) {
                AFXDP_LOG_ERR("Chain spec is empty");
                return -EINVAL;
        }

        /* Validate all NF names before initializing */
        for (uint16_t i = 0; i < num_nfs; i++) {
                if (!afxdp_nf_lookup_type(tokens[i])) {
                        AFXDP_LOG_ERR("NF type '%s' not found in registry", tokens[i]);
                        afxdp_nf_print_registry();
                        return -ENOENT;
                }
        }

        ret = afxdp_chain_init(ctx, num_nfs, out_chain, xsk, label);
        if (ret)
                return ret;

        /* Assign the registered function table to each NF. */
        for (uint16_t i = 0; i < num_nfs; i++) {
                struct afxdp_nf_type *type = afxdp_nf_lookup_type(tokens[i]);
                struct afxdp_nf *nf = &(*out_chain)->nfs[i];

                nf->function_table = &type->ftable;

                AFXDP_LOG_INFO("Chain[%u]: %s (handler=%p)",
                               i, tokens[i], (void *)(uintptr_t)type->ftable.pkt_handler);
        }

        AFXDP_LOG_INFO("Chain initialized from spec: \"%s\" (%u NFs)", spec, num_nfs);
        return 0;
}
