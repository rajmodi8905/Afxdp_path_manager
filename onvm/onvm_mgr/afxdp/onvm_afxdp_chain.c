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

    Handles:
      - Packet holder pool (pre-allocated, stack-based free-list)
      - Per-NF ring creation and registration
      - Chain forwarding loop (RX → handler → action routing → TX)
      - Resource teardown

******************************************************************************/

#include "onvm_afxdp_chain.h"
#include "onvm_afxdp_nf_registry.h"

#include <string.h>
#include <inttypes.h>

#include <rte_ring.h>
#include <rte_mbuf.h>

_Static_assert(sizeof(struct afxdp_pkt_holder) == AFXDP_HOLDER_ELEMENT_SIZE,
               "AFXDP_HOLDER_ELEMENT_SIZE must match sizeof(struct afxdp_pkt_holder)");

/******************************* Holder Pool **********************************/

struct afxdp_pkt_holder *
afxdp_holder_alloc(struct afxdp_chain_ctx *chain) {
        struct afxdp_pkt_holder *holder = NULL;
        if (afxdp_holder_alloc_burst(chain, &holder, 1) != 1)
                return NULL;
        return holder;
}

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

void
afxdp_holder_free(struct afxdp_chain_ctx *chain,
                  struct afxdp_pkt_holder *holder) {
        (void)afxdp_holder_free_burst(chain, &holder, 1);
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

int
afxdp_chain_init(struct afxdp_manager_ctx *ctx, uint16_t num_nfs,
                 struct afxdp_chain_ctx **out_chain,
                 struct afxdp_socket_info *xsk,
                 const char *label,
                 bool needs_holders) {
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
        chain->ring_backend = AFXDP_DEFAULT_RING_BACKEND;
        chain->xsk = xsk;
        chain->uses_mbufs = !needs_holders;

        /* ---- Set up packet holder pool (only for AF_XDP chains) ---- */
        if (needs_holders) {
                chain->holder_pool_size = xsk && xsk->slice_frame_count
                        ? xsk->slice_frame_count : AFXDP_PKT_HOLDER_POOL_SIZE;

                if (ctx->packet_buffer) {
                        /* Embed the holder pool in the tail of the hugepage buffer */
                        chain->holder_pool = (struct afxdp_pkt_holder *)(
                                (uint8_t *)ctx->packet_buffer + AFXDP_UMEM_TOTAL_BYTES);
                        chain->holder_pool_embedded = true;
                        memset(chain->holder_pool, 0,
                               chain->holder_pool_size * sizeof(struct afxdp_pkt_holder));
                } else {
                        /* Fallback to heap allocation */
                        chain->holder_pool = (struct afxdp_pkt_holder *)calloc(
                                chain->holder_pool_size, sizeof(struct afxdp_pkt_holder));
                        if (!chain->holder_pool) {
                                AFXDP_LOG_ERR("Chain init: failed to allocate holder pool");
                                free(chain);
                                return -ENOMEM;
                        }
                        chain->holder_pool_embedded = false;
                }
        } else {
                chain->holder_pool = NULL;
                chain->holder_pool_size = 0;
                chain->holder_pool_embedded = false;
        }

        /* Create rte_ring-based MPSC free-list for holders.
         * Skipped for DPDK chains that use rte_mbuf instead. */
        if (needs_holders) {
                uint32_t ring_sz = chain->holder_pool_size * 2;
                char ring_name[64];
                snprintf(ring_name, sizeof(ring_name),
                         "%.32s_holder_free", chain->label);
                chain->holder_free_ring = rte_ring_create(
                        ring_name, ring_sz,
                        rte_socket_id(), RING_F_SC_DEQ);
                if (!chain->holder_free_ring) {
                        AFXDP_LOG_ERR("Chain init: failed to create holder free ring");
                        if (!chain->holder_pool_embedded)
                                free(chain->holder_pool);
                        free(chain);
                        return -ENOMEM;
                }

                /* Populate free ring */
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

                AFXDP_LOG_INFO("Chain [%s]: holder pool %s (%u holders, %lu bytes each)",
                               chain->label,
                               chain->holder_pool_embedded
                                   ? "embedded in UMEM buffer" : "heap-allocated",
                               chain->holder_pool_size,
                               (unsigned long)sizeof(struct afxdp_pkt_holder));
        } else {
                chain->holder_free_ring = NULL;
                AFXDP_LOG_INFO("Chain [%s]: no holder pool (rte_mbuf mode)",
                               chain->label);
        }

        /* ---- Create per-NF rings and register callbacks ---- */
        for (i = 0; i < num_nfs; i++) {
                struct afxdp_nf *nf = &chain->nfs[i];
                char ring_name[64];

                nf->nf_id = i;
                nf->chain_position = i;
                nf->active = true;

                if (chain->ring_backend == AFXDP_RING_BE_RTE) {
#if (AFXDP_DEFAULT_RING_BACKEND == AFXDP_RING_BACKEND_RTE)
                        /* A single NF is attached directly to the AF_XDP RX/TX
                         * endpoints. Multi-NF chains use NF RX/TX rte_rings
                         * and the manager routes holder pointers between them. */
                        if (num_nfs == 1) {
                                nf->rx_ring = NULL;
                                nf->tx_ring = NULL;
                                nf->rx_ring_custom = NULL;
                                nf->tx_ring_custom = NULL;
                                goto nf_ready;
                        }

                        /* These rings carry afxdp_pkt_holder pointers only. */
                        snprintf(ring_name, sizeof(ring_name),
                                 "%.32s_nf%u_rx", chain->label, i);
                        nf->rx_ring = rte_ring_create(ring_name,
                                        AFXDP_NF_RING_SIZE,
                                        rte_socket_id(),
                                        RING_F_SP_ENQ | RING_F_SC_DEQ);
                        if (!nf->rx_ring) {
                                AFXDP_LOG_ERR("Chain init: rte_ring_create RX failed for NF %u", i);
                                goto fail_rings;
                        }

                        snprintf(ring_name, sizeof(ring_name),
                                 "%.32s_nf%u_tx", chain->label, i);
                        nf->tx_ring = rte_ring_create(ring_name,
                                        AFXDP_NF_RING_SIZE,
                                        rte_socket_id(),
                                        RING_F_SP_ENQ | RING_F_SC_DEQ);
                        if (!nf->tx_ring) {
                                AFXDP_LOG_ERR("Chain init: rte_ring_create TX failed for NF %u", i);
                                rte_ring_free((struct rte_ring *)nf->rx_ring);
                                nf->rx_ring = NULL;
                                goto fail_rings;
                        }
                        nf->rx_ring_custom = NULL;
                        nf->tx_ring_custom = NULL;
#endif
                } else {
                        nf->rx_ring = NULL;
                        nf->tx_ring = NULL;

                        /* Create custom SPSC RX ring */
                        snprintf(ring_name, sizeof(ring_name), "nf%u_rx", i);
                        nf->rx_ring_custom = afxdp_ring_create(ring_name,
                                                                AFXDP_NF_RING_SIZE);
                        if (!nf->rx_ring_custom) {
                                AFXDP_LOG_ERR("Chain init: failed to create RX ring for NF %u", i);
                                goto fail_rings;
                        }

                        /* Create custom SPSC TX ring */
                        snprintf(ring_name, sizeof(ring_name), "nf%u_tx", i);
                        nf->tx_ring_custom = afxdp_ring_create(ring_name,
                                                                AFXDP_NF_RING_SIZE);
                        if (!nf->tx_ring_custom) {
                                AFXDP_LOG_ERR("Chain init: failed to create TX ring for NF %u", i);
                                afxdp_ring_free(nf->rx_ring_custom);
                                nf->rx_ring_custom = NULL;
                                goto fail_rings;
                        }
                }

nf_ready:
                /* handler is set by the caller after afxdp_chain_init()
                 * returns (e.g., afxdp_chain_init_from_spec assigns function_table
                 * and nf->handler). */
                nf->handler = NULL;
                chain->chain_order[i] = i;
                memset(&nf->stats, 0, sizeof(nf->stats));

                AFXDP_LOG_INFO("Chain: NF %u initialized", i);
        }

        *out_chain = chain;

        AFXDP_LOG_INFO("========================================");
        AFXDP_LOG_INFO("  NF Chain [%s] Initialized: %u NFs",
                       chain->label, num_nfs);
        if (num_nfs == 1 && chain->ring_backend == AFXDP_RING_BE_RTE) {
                AFXDP_LOG_INFO("  Topology: AF_XDP RX -> holder -> NF 0 -> AF_XDP TX");
                AFXDP_LOG_INFO("  NF transport rings: none (no NF-to-NF boundary)");
        } else {
                AFXDP_LOG_INFO("  Topology: AF_XDP RX -> NF RX/TX rte_rings -> "
                               "manager routing -> AF_XDP TX");
                AFXDP_LOG_INFO("  Ring backend: %s",
                               chain->ring_backend == AFXDP_RING_BE_CUSTOM
                                   ? "CUSTOM SPSC" : "DPDK rte_ring");
                AFXDP_LOG_INFO("  Ring size: %d  Burst: %d",
                               AFXDP_NF_RING_SIZE, AFXDP_NF_RING_BURST);
        }
        AFXDP_LOG_INFO("========================================");

        return 0;

fail_rings:
        /* Clean up any rings we already created */
        for (uint16_t j = 0; j < i; j++) {
                if (chain->ring_backend == AFXDP_RING_BE_RTE) {
#if (AFXDP_DEFAULT_RING_BACKEND == AFXDP_RING_BACKEND_RTE)
                        if (chain->nfs[j].rx_ring)
                                rte_ring_free((struct rte_ring *)chain->nfs[j].rx_ring);
                        if (chain->nfs[j].tx_ring)
                                rte_ring_free((struct rte_ring *)chain->nfs[j].tx_ring);
#endif
                } else {
                        afxdp_ring_free(chain->nfs[j].rx_ring_custom);
                        afxdp_ring_free(chain->nfs[j].tx_ring_custom);
                }
        }
        if (chain->holder_free_ring)
                rte_ring_free((struct rte_ring *)chain->holder_free_ring);
        if (!chain->holder_pool_embedded && chain->holder_pool)
                free(chain->holder_pool);
        free(chain);
        return -ENOMEM;
}

/******************************* Chain Forward ********************************/

/*
 * RX side of one NF: dequeue from its RX ring, call handler, enqueue
 * processed packets to the NF's own TX ring.
 */
static void
afxdp_chain_rx_nf(struct afxdp_chain_ctx *chain, uint16_t nf_idx) {
        struct afxdp_nf *nf = &chain->nfs[nf_idx];
        struct afxdp_pkt_holder *batch[AFXDP_NF_RING_BURST];
        uint32_t dequeued, i;

        if (!nf->active || !nf->rx_ring_custom)
                return;

        /* Dequeue burst from NF's RX ring */
        dequeued = afxdp_ring_dequeue_burst(
                nf->rx_ring_custom, (void **)batch, AFXDP_NF_RING_BURST);

        for (i = 0; i < dequeued; i++) {
                struct afxdp_pkt_holder *pkt = batch[i];

                /* Update NF RX stats */
                AFXDP_COUNTER_INC(&nf->stats, rx_packets);
                AFXDP_COUNTER_ADD(&nf->stats, rx_bytes, pkt->desc.len);

                pkt->meta.chain_index = nf->chain_position;

                /* Call the NF handler */
                if (nf->handler) {
                        nf->handler(pkt, nf);
                }

                if (pkt->meta.action == AFXDP_NF_ACTION_DROP) {
                        AFXDP_COUNTER_INC(&nf->stats, dropped);
                        afxdp_free_umem_frame(chain->xsk, pkt->desc.umem_addr);
                        afxdp_holder_free(chain, pkt);
                        continue;
                }

                /* Enqueue to NF's own TX ring (non-DROP packets only) */
                if (afxdp_ring_enqueue(nf->tx_ring_custom, pkt) != 0) {
                        /* TX ring full — drop due to back-pressure */
                        AFXDP_COUNTER_INC(&nf->stats, dropped);
                        afxdp_free_umem_frame(chain->xsk, pkt->desc.umem_addr);
                        afxdp_holder_free(chain, pkt);
                }
        }
}

/*
 * TX side of one NF: dequeue from its TX ring, route based on action.
 *
 * Packets with ACTION_NEXT go to the next NF's RX ring.
 * Packets with ACTION_OUT are collected for egress.
 * Packets with ACTION_DROP are freed back to the holder pool.
 * Packets with ACTION_TONF go to the specified destination NF's RX ring.
 */
static uint32_t
afxdp_chain_tx_nf(struct afxdp_chain_ctx *chain,
                  uint16_t nf_idx,
                  struct afxdp_pkt_holder **egress_holders,
                  uint32_t max_egress,
                  uint32_t egress_count) {
        struct afxdp_nf *nf = &chain->nfs[nf_idx];
        struct afxdp_pkt_holder *batch[AFXDP_NF_RING_BURST];
        uint32_t dequeued, i;

        if (!nf->active || !nf->tx_ring_custom)
                return egress_count;

        /* Dequeue burst from NF's TX ring */
        dequeued = afxdp_ring_dequeue_burst(
                nf->tx_ring_custom, (void **)batch, AFXDP_NF_RING_BURST);

        for (i = 0; i < dequeued; i++) {
                struct afxdp_pkt_holder *pkt = batch[i];

                /* Route based on action */
                switch (pkt->meta.action) {
                case AFXDP_NF_ACTION_NEXT: {
                        /* Forward to next NF in chain */
                        uint16_t next_pos = nf->chain_position + 1;
                        if (next_pos < chain->chain_length) {
                                uint16_t next_id = chain->chain_order[next_pos];
                                struct afxdp_nf *next_nf = &chain->nfs[next_id];
                                pkt->meta.chain_index = next_pos;
                                if (afxdp_ring_enqueue(next_nf->rx_ring_custom,
                                                       pkt) != 0) {
                                        AFXDP_COUNTER_INC(&nf->stats, dropped);
                                        afxdp_free_umem_frame(chain->xsk, pkt->desc.umem_addr);
                                        afxdp_holder_free(chain, pkt);
                                } else {
                                        AFXDP_COUNTER_INC(&nf->stats, tx_packets);
                                        AFXDP_COUNTER_ADD(&nf->stats, tx_bytes,
                                                          pkt->desc.len);
                                }
                        } else {
                                /* Last NF in chain — treat as OUT */
                                if (egress_count < max_egress) {
                                        egress_holders[egress_count++] = pkt;
                                        AFXDP_COUNTER_INC(&nf->stats, tx_packets);
                                        AFXDP_COUNTER_ADD(&nf->stats, tx_bytes,
                                                          pkt->desc.len);
                                } else {
                                        AFXDP_COUNTER_INC(&nf->stats, dropped);
                                        afxdp_free_umem_frame(chain->xsk, pkt->desc.umem_addr);
                                        afxdp_holder_free(chain, pkt);
                                }
                        }
                        break;
                }

                case AFXDP_NF_ACTION_OUT:
                        /* Send to NIC egress */
                        if (egress_count < max_egress) {
                                egress_holders[egress_count++] = pkt;
                                AFXDP_COUNTER_INC(&nf->stats, tx_packets);
                                AFXDP_COUNTER_ADD(&nf->stats, tx_bytes,
                                                  pkt->desc.len);
                        } else {
                                AFXDP_COUNTER_INC(&nf->stats, dropped);
                                afxdp_free_umem_frame(chain->xsk, pkt->desc.umem_addr);
                                afxdp_holder_free(chain, pkt);
                        }
                        break;

                case AFXDP_NF_ACTION_TONF: {
                        /* Send to a specific NF */
                        uint16_t dest = pkt->meta.destination;
                        if (dest < chain->chain_length &&
                            chain->nfs[dest].active) {
                                if (afxdp_ring_enqueue(
                                        chain->nfs[dest].rx_ring_custom,
                                        pkt) != 0) {
                                        AFXDP_COUNTER_INC(&nf->stats, dropped);
                                        afxdp_free_umem_frame(chain->xsk, pkt->desc.umem_addr);
                                        afxdp_holder_free(chain, pkt);
                                } else {
                                        AFXDP_COUNTER_INC(&nf->stats, tx_packets);
                                        AFXDP_COUNTER_ADD(&nf->stats, tx_bytes,
                                                          pkt->desc.len);
                                }
                        } else {
                                AFXDP_COUNTER_INC(&nf->stats, dropped);
                                afxdp_free_umem_frame(chain->xsk, pkt->desc.umem_addr);
                                afxdp_holder_free(chain, pkt);
                        }
                        break;
                }

                case AFXDP_NF_ACTION_DROP:
                default:
                        /* Drop packet */
                        AFXDP_COUNTER_INC(&nf->stats, dropped);
                        afxdp_free_umem_frame(chain->xsk, pkt->desc.umem_addr);
                        afxdp_holder_free(chain, pkt);
                        break;
                }
        }

        return egress_count;
}

uint32_t
afxdp_chain_forward(struct afxdp_chain_ctx *chain,
                    struct afxdp_pkt_holder **egress_holders,
                    uint32_t max_egress) {
        uint32_t egress_count = 0;
        uint16_t i;

        /*
         *   for each NF in chain order:
         *     (a) dequeue from NF RX ring, call handler, enqueue to NF TX ring
         *     (b) drain NF TX ring and route: ACTION_NEXT → next NF's RX ring,
         *         ACTION_OUT → egress, ACTION_DROP → free
         *
         * With this layout, packets produced by NF[i] land in NF[i+1]'s RX ring
         * in step (b), and step (a) of the very next iteration immediately picks
         * them up.  The pipeline is fully drained in a single forward call.
         */
        for (i = 0; i < chain->chain_length; i++) {
                uint16_t nf_id = chain->chain_order[i];

                /* (a) Run this NF's handler; results go to its TX ring. */
                afxdp_chain_rx_nf(chain, nf_id);

                /* (b) Route TX ring output to the next NF or egress. */
                egress_count = afxdp_chain_tx_nf(
                        chain, nf_id, egress_holders, max_egress, egress_count);
        }

        return egress_count;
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
                if (chain->ring_backend == AFXDP_RING_BE_RTE) {
                        if (nf->rx_ring)
                                rx_depth = rte_ring_count(
                                        (const struct rte_ring *)nf->rx_ring);
                        if (nf->tx_ring)
                                tx_depth = rte_ring_count(
                                        (const struct rte_ring *)nf->tx_ring);
                }
                printf("  NF %u: RX %" PRIu64 " pkts (%" PRIu64 " B)  "
                       "TX %" PRIu64 " pkts (%" PRIu64 " B)  "
                       "Dropped %" PRIu64 "\n",
                       nf->nf_id,
                       AFXDP_COUNTER_LOAD(&nf->stats, rx_packets),
                       AFXDP_COUNTER_LOAD(&nf->stats, rx_bytes),
                       AFXDP_COUNTER_LOAD(&nf->stats, tx_packets),
                       AFXDP_COUNTER_LOAD(&nf->stats, tx_bytes),
                       AFXDP_COUNTER_LOAD(&nf->stats, dropped));
                printf("{\"native_nf\":%u,\"ready\":true,"
                       "\"rx_packets\":%" PRIu64 ",\"rx_bytes\":%" PRIu64 ","
                       "\"tx_packets\":%" PRIu64 ",\"tx_bytes\":%" PRIu64 ","
                       "\"drops\":%" PRIu64 ",\"rx_ring_full\":%" PRIu64 ","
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

        /* Drain and free per-NF rings */
        for (i = 0; i < chain->chain_length; i++) {
                struct afxdp_nf *nf = &chain->nfs[i];
                void *item;

                if (chain->ring_backend == AFXDP_RING_BE_RTE) {
#if (AFXDP_DEFAULT_RING_BACKEND == AFXDP_RING_BACKEND_RTE)
                        /* Drain and free rte_ring RX */
                        if (nf->rx_ring) {
                                while (rte_ring_dequeue(
                                               (struct rte_ring *)nf->rx_ring,
                                               &item) == 0) {
                                        if (chain->uses_mbufs)
                                                rte_pktmbuf_free((struct rte_mbuf *)item);
                                        else {
                                                struct afxdp_pkt_holder *holder = item;
                                                if (chain->xsk)
                                                        afxdp_free_umem_frame(
                                                                chain->xsk,
                                                                holder->desc.umem_addr);
                                                afxdp_holder_free(chain, holder);
                                        }
                                }
                                rte_ring_free((struct rte_ring *)nf->rx_ring);
                                nf->rx_ring = NULL;
                        }
                        /* Drain and free rte_ring TX */
                        if (nf->tx_ring) {
                                while (rte_ring_dequeue(
                                               (struct rte_ring *)nf->tx_ring,
                                               &item) == 0) {
                                        if (chain->uses_mbufs)
                                                rte_pktmbuf_free((struct rte_mbuf *)item);
                                        else {
                                                struct afxdp_pkt_holder *holder = item;
                                                if (chain->xsk)
                                                        afxdp_free_umem_frame(
                                                                chain->xsk,
                                                                holder->desc.umem_addr);
                                                afxdp_holder_free(chain, holder);
                                        }
                                }
                                rte_ring_free((struct rte_ring *)nf->tx_ring);
                                nf->tx_ring = NULL;
                        }
#endif
                } else {
                        if (nf->rx_ring_custom) {
                                while (afxdp_ring_dequeue_burst(
                                               nf->rx_ring_custom,
                                               &item, 1) > 0) {
                                        struct afxdp_pkt_holder *holder = item;
                                        if (chain->xsk)
                                                afxdp_free_umem_frame(chain->xsk,
                                                                      holder->desc.umem_addr);
                                        afxdp_holder_free(chain, holder);
                                }
                                afxdp_ring_free(nf->rx_ring_custom);
                                nf->rx_ring_custom = NULL;
                        }
                        if (nf->tx_ring_custom) {
                                while (afxdp_ring_dequeue_burst(
                                               nf->tx_ring_custom,
                                               &item, 1) > 0) {
                                        struct afxdp_pkt_holder *holder = item;
                                        if (chain->xsk)
                                                afxdp_free_umem_frame(chain->xsk,
                                                                      holder->desc.umem_addr);
                                        afxdp_holder_free(chain, holder);
                                }
                                afxdp_ring_free(nf->tx_ring_custom);
                                nf->tx_ring_custom = NULL;
                        }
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
                           const char *label,
                           bool needs_holders) {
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

        ret = afxdp_chain_init(ctx, num_nfs, out_chain, xsk, label, needs_holders);
        if (ret)
                return ret;

        /* Assign function tables and packet_buffer to each NF */
        for (uint16_t i = 0; i < num_nfs; i++) {
                struct afxdp_nf_type *type = afxdp_nf_lookup_type(tokens[i]);
                struct afxdp_nf *nf = &(*out_chain)->nfs[i];

                nf->function_table = &type->ftable;
                nf->handler = type->ftable.pkt_handler;  /* keep in sync */
                nf->packet_buffer = ctx->packet_buffer;
                nf->nf_state = NULL;

                AFXDP_LOG_INFO("Chain[%u]: %s (handler=%p)",
                               i, tokens[i], (void *)(uintptr_t)type->ftable.pkt_handler);
        }

        AFXDP_LOG_INFO("Chain initialized from spec: \"%s\" (%u NFs)", spec, num_nfs);
        return 0;
}
