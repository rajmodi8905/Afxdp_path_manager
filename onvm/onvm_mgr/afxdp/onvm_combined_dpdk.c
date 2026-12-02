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

                          onvm_combined_dpdk.c

    Thin wrapper: AF_XDP Socket 1 (Port 1, Slice B) <-> rte_mbuf.

    This module bridges the gap between our AF_XDP-managed Socket 1 and
    the DPDK rte_mbuf world used by openNetVM NF processes.  It does NOT
    use DPDK's AF_XDP PMD.  Instead, it directly dequeues from the AF_XDP
    RX ring, copies payloads into rte_mbufs (allocated from a standard
    rte_mempool), and hands them to NFs via rte_ring.  The reverse path
    copies rte_mbuf payloads into Slice B UMEM frames and submits them
    to the AF_XDP TX ring.

    Data flow:
      RX: NIC Port 1 -> XDP -> AF_XDP Socket 1 RX Ring
              -> combined_dpdk_rx() copies to rte_mbuf
              -> rte_ring enqueue to NF rx_q

      TX: NF tx_q -> rte_ring dequeue
              -> combined_dpdk_tx() copies to UMEM Slice B frame
              -> AF_XDP Socket 1 TX Ring -> XDP -> NIC Port 1

******************************************************************************/

#include "onvm_combined_dpdk.h"
#include "onvm_afxdp.h"
#include "onvm_afxdp_chain.h"
#include "onvm_afxdp_pkt_helper.h"
#include "onvm_combined_control.h"
#include "onvm_crosschain_ipc.h"

#include <rte_eal.h>
#include <rte_lcore.h>
#include <rte_log.h>
#include <rte_errno.h>

/*****************************************************************************
 *  Initialization
 *****************************************************************************/

int
combined_dpdk_init(struct afxdp_manager_ctx *ctx) {
        /*
         * Create a standard rte_mempool for rte_mbuf wrappers.
         * These mbufs hold copies of packets received from AF_XDP Socket 1,
         * allowing openNetVM NFs (which expect rte_mbuf pointers) to process them.
         */
        ctx->dpdk_mempool = rte_pktmbuf_pool_create(
                PKTMBUF_POOL_NAME,
                COMBINED_DPDK_MBUF_POOL_SIZE,
                256,                             /* cache size */
                0,                               /* priv size */
                RTE_MBUF_DEFAULT_BUF_SIZE,       /* data room size */
                rte_socket_id());

        if (!ctx->dpdk_mempool) {
                AFXDP_LOG_ERR("Failed to create DPDK mbuf pool: %s",
                              rte_strerror(rte_errno));
                return -rte_errno;
        }

        AFXDP_LOG_INFO("Combined DPDK wrapper initialized:");
        AFXDP_LOG_INFO("  mbuf pool: %u mbufs x %u bytes",
                       COMBINED_DPDK_MBUF_POOL_SIZE,
                       (unsigned)RTE_MBUF_DEFAULT_BUF_SIZE);

        return 0;
}

/*****************************************************************************
 *  Packet I/O
 *****************************************************************************/

uint16_t
combined_dpdk_rx(struct afxdp_manager_ctx *ctx,
                 struct rte_mbuf **bufs, uint16_t max_pkts) {
        struct afxdp_socket_info *xsk = ctx->xsk_socket_dpdk;
        uint32_t idx_rx = 0;
        uint32_t idx_fq = 0;
        uint16_t rcvd_out = 0;

        if (max_pkts > COMBINED_DPDK_BATCH_SIZE)
                max_pkts = COMBINED_DPDK_BATCH_SIZE;

        /* Peek only the number the caller and local arrays can hold. */
        unsigned int rcvd = xsk_ring_cons__peek(&xsk->rx, max_pkts, &idx_rx);
        if (rcvd == 0)
                return 0;

        /* Process each received packet. Ownership of every RX frame ends
         * here, after either one successful copy or a counted drop. */
        for (unsigned int i = 0; i < rcvd; i++) {
                const struct xdp_desc *desc =
                        xsk_ring_cons__rx_desc(&xsk->rx, idx_rx + i);
                uint64_t addr = desc->addr;
                uint32_t len  = desc->len;

                (void)afxdp_frame_transition(xsk, addr, AFXDP_FRAME_FILL,
                                             AFXDP_FRAME_MBUF_COPY_SOURCE);

                if (len == 0 || len > COMBINED_MAX_PACKET_SIZE ||
                    len > AFXDP_FRAME_SIZE) {
                        afxdp_free_umem_frame(xsk, addr);
                        AFXDP_COUNTER_INC(&xsk->stats, rx_dropped);
                        AFXDP_COUNTER_INC(&xsk->stats, copy_rx_failures);
                        continue;
                }

                struct rte_mbuf *m = rte_pktmbuf_alloc(ctx->dpdk_mempool);
                if (unlikely(!m)) {
                        afxdp_free_umem_frame(xsk, addr);
                        AFXDP_COUNTER_INC(&xsk->stats, rx_dropped);
                        AFXDP_COUNTER_INC(&xsk->stats, copy_rx_failures);
                        AFXDP_COUNTER_INC(&xsk->stats, mbuf_exhausted);
                        continue;
                }

                void *pkt_data = xsk_umem__get_data(xsk->umem->buffer, addr);
                if (combined_copy_frame_to_mbuf(m, pkt_data, len) != 0) {
                        rte_pktmbuf_free(m);
                        afxdp_free_umem_frame(xsk, addr);
                        AFXDP_COUNTER_INC(&xsk->stats, rx_dropped);
                        AFXDP_COUNTER_INC(&xsk->stats, copy_rx_failures);
                        continue;
                }

                m->port = 1;
                {
                        struct onvm_pkt_meta *meta = onvm_get_pkt_meta(m);
                        memset(meta, 0, sizeof(*meta));
                        meta->action = ONVM_NF_ACTION_NEXT;
                        meta->chain_index = 0;
                }

                bufs[rcvd_out++] = m;

                /* Return UMEM frame to Slice B free pool immediately */
                afxdp_free_umem_frame(xsk, addr);

                /* Update stats */
                AFXDP_COUNTER_INC(&xsk->stats, rx_packets);
                AFXDP_COUNTER_ADD(&xsk->stats, rx_bytes, len);
                AFXDP_COUNTER_INC(&xsk->stats, copy_rx_packets);
                AFXDP_COUNTER_ADD(&xsk->stats, copy_rx_bytes, len);
        }

        /* Release RX ring descriptors */
        xsk_ring_cons__release(&xsk->rx, rcvd);

        /*
         * Refill the Fill Ring with free Slice B frames so the kernel
         * has buffers available for new incoming packets.
         *
         * Replace at most the frames just received (stock = rcvd): frames
         * outstanding in the kernel then stay at or below the bootstrap
         * count, which must fit in the RX ring (onvm_afxdp_config.h).
         */
        {
                struct xsk_ring_prod *fq = AFXDP_XSK_FQ(xsk);
                uint64_t frames[COMBINED_DPDK_BATCH_SIZE];
                unsigned int stock = rcvd;
                unsigned int allocated = 0;
                if (stock > COMBINED_DPDK_BATCH_SIZE)
                        stock = COMBINED_DPDK_BATCH_SIZE;
                {
                        unsigned int available = xsk_prod_nb_free(fq, stock);
                        if (available < stock)
                                stock = available;
                }
                for (unsigned int j = 0; j < stock; j++) {
                        uint64_t frame = afxdp_alloc_umem_frame(xsk);
                        if (frame == AFXDP_INVALID_UMEM_FRAME)
                                break;
                        frames[allocated++] = frame;
                }
                if (allocated > 0) {
                        int reserved = xsk_ring_prod__reserve(fq, allocated,
                                                              &idx_fq);
                        if (reserved == (int)allocated) {
                                for (unsigned int j = 0; j < allocated; j++) {
                                        (void)afxdp_frame_transition(
                                                xsk, frames[j],
                                                AFXDP_FRAME_ALLOCATED,
                                                AFXDP_FRAME_FILL);
                                        *xsk_ring_prod__fill_addr(fq,
                                                                  idx_fq + j) = frames[j];
                                }
                                xsk_ring_prod__submit(fq, allocated);
                                AFXDP_COUNTER_ADD(&xsk->stats, fill_submitted,
                                                  allocated);
                        } else {
                                for (unsigned int j = 0; j < allocated; j++)
                                        afxdp_free_umem_frame(xsk, frames[j]);
                                AFXDP_COUNTER_INC(&xsk->stats, fill_exhausted);
                        }
                }
        }

        return rcvd_out;
}

uint16_t
combined_dpdk_tx(struct afxdp_manager_ctx *ctx,
                 struct rte_mbuf **bufs, uint16_t nb_pkts) {
        struct afxdp_socket_info *xsk = ctx->xsk_socket_dpdk;
        uint64_t frames[COMBINED_DPDK_BATCH_SIZE];
        uint32_t lengths[COMBINED_DPDK_BATCH_SIZE];
        uint32_t idx_tx = 0;
        uint16_t prepared = 0;

        if (nb_pkts == 0)
                return 0;

        /* This function consumes every input mbuf exactly once, including
         * validation, allocation and ring-reservation failures. */
        for (unsigned int i = 0; i < nb_pkts; i++) {
                struct rte_mbuf *m = bufs[i];
                int payload_len;
                uint32_t pkt_len;

                if (i >= COMBINED_DPDK_BATCH_SIZE) {
                        rte_pktmbuf_free(m);
                        AFXDP_COUNTER_INC(&xsk->stats, tx_dropped);
                        AFXDP_COUNTER_INC(&xsk->stats, copy_tx_failures);
                        continue;
                }
                payload_len = combined_mbuf_payload_length(m);
                if (payload_len < 0 || payload_len > AFXDP_FRAME_SIZE) {
                        rte_pktmbuf_free(m);
                        AFXDP_COUNTER_INC(&xsk->stats, tx_dropped);
                        AFXDP_COUNTER_INC(&xsk->stats, copy_tx_failures);
                        continue;
                }
                pkt_len = (uint32_t)payload_len;

                uint64_t frame = afxdp_alloc_umem_frame(xsk);
                if (frame == AFXDP_INVALID_UMEM_FRAME) {
                        rte_pktmbuf_free(m);
                        AFXDP_COUNTER_INC(&xsk->stats, tx_dropped);
                        AFXDP_COUNTER_INC(&xsk->stats, copy_tx_failures);
                        continue;
                }

                void *dst = xsk_umem__get_data(xsk->umem->buffer, frame);
                if (combined_copy_mbuf_to_frame(m, dst, AFXDP_FRAME_SIZE) < 0) {
                        afxdp_free_umem_frame(xsk, frame);
                        rte_pktmbuf_free(m);
                        AFXDP_COUNTER_INC(&xsk->stats, tx_dropped);
                        AFXDP_COUNTER_INC(&xsk->stats, copy_tx_failures);
                        continue;
                }
                (void)afxdp_reflect_eth_frame(dst, pkt_len);
                frames[prepared] = frame;
                lengths[prepared] = pkt_len;
                prepared++;
                AFXDP_COUNTER_INC(&xsk->stats, copy_tx_packets);
                AFXDP_COUNTER_ADD(&xsk->stats, copy_tx_bytes, pkt_len);
                rte_pktmbuf_free(m);
        }

        if (prepared == 0)
                return 0;

        unsigned int reserved = xsk_ring_prod__reserve(&xsk->tx, prepared,
                                                        &idx_tx);
        if (reserved != prepared) {
                for (uint16_t i = 0; i < prepared; i++)
                        afxdp_free_umem_frame(xsk, frames[i]);
                AFXDP_COUNTER_ADD(&xsk->stats, tx_dropped, prepared);
                AFXDP_COUNTER_ADD(&xsk->stats, copy_tx_failures, prepared);
                return 0;
        }

        for (uint16_t i = 0; i < prepared; i++) {
                struct xdp_desc *tx_desc =
                        xsk_ring_prod__tx_desc(&xsk->tx, idx_tx + i);
                (void)afxdp_frame_transition(xsk, frames[i],
                                             AFXDP_FRAME_ALLOCATED,
                                             AFXDP_FRAME_TX);
                tx_desc->addr = frames[i];
                tx_desc->len = lengths[i];
                AFXDP_COUNTER_INC(&xsk->stats, tx_packets);
                AFXDP_COUNTER_ADD(&xsk->stats, tx_bytes, lengths[i]);
        }
        xsk_ring_prod__submit(&xsk->tx, prepared);
        __atomic_fetch_add(&xsk->outstanding_tx, prepared, __ATOMIC_RELAXED);
        afxdp_complete_tx(xsk);
        return prepared;
}

/*****************************************************************************
 *  Worker Threads
 *****************************************************************************/

/*
 * DPDK RX thread — receives from AF_XDP Socket 1, copies to rte_mbuf,
 * and enqueues into Port 1's NF chain for processing.
 *
 * If no chain is configured, falls back to loopback mode.
 */
void *
combined_dpdk_rx_thread(void *arg) {
        struct afxdp_manager_ctx *ctx = (struct afxdp_manager_ctx *)arg;
        struct rte_mbuf *bufs[COMBINED_DPDK_BATCH_SIZE];
        struct pollfd fds[2];
        nfds_t fd_count = 1;
        bool ipc_first = true;

        memset(fds, 0, sizeof(fds));
        fds[0].fd = xsk_socket__fd(ctx->xsk_socket_dpdk->xsk);
        fds[0].events = POLLIN;
        if (ctx->crosschain && ctx->crosschain->a2o_rule.enabled) {
                fds[1].fd = ctx->crosschain->a2o_eventfd;
                fds[1].events = POLLIN;
                fd_count = 2;
        }

        afxdp_set_thread_affinity(ctx->port1_rx_core);
        AFXDP_LOG_INFO("ONVM compatibility RX thread started on core %d",
                       ctx->port1_rx_core);

        while (!ctx->global_exit) {
                bool ipc_pending = ctx->crosschain &&
                        ctx->crosschain->a2o_rule.enabled &&
                        rte_ring_count(ctx->crosschain->afxdp_to_onvm) > 0;

                if (ctx->cfg.xsk_poll_mode && !ipc_pending) {
                        int poll_ret = poll(fds, fd_count, 100);
                        if (poll_ret < 0 && errno != EINTR) {
                                AFXDP_LOG_ERR("Port 1 poll failed: %s",
                                              strerror(errno));
                                ctx->global_exit = true;
                                break;
                        }
                        if (poll_ret <= 0)
                                continue;
                        if (fd_count == 2 && (fds[1].revents & POLLIN))
                                crosschain_drain_eventfd(fds[1].fd);
                }

                if (ipc_first) {
                        (void)crosschain_import_a2o(ctx, AFXDP_IPC_BURST);
                }
                {
                        uint16_t nb_rx = combined_dpdk_rx(
                                ctx, bufs, COMBINED_DPDK_BATCH_SIZE);
                        if (nb_rx > 0)
                                (void)combined_onvm_enqueue_ingress(
                                        ctx, bufs, nb_rx);
                }
                if (!ipc_first)
                        (void)crosschain_import_a2o(ctx, AFXDP_IPC_BURST);
                ipc_first = !ipc_first;
        }

        AFXDP_LOG_INFO("ONVM compatibility RX thread exiting");
        return NULL;
}
/*
 * DPDK TX thread — drains Port 1 NF chain tx_rings and transmits
 * via AF_XDP Socket 1 TX ring.
 */
void *
combined_dpdk_tx_thread(void *arg) {
        struct afxdp_manager_ctx *ctx = (struct afxdp_manager_ctx *)arg;

        afxdp_set_thread_affinity(ctx->port1_tx_core);
        AFXDP_LOG_INFO("ONVM compatibility TX thread started on core %d",
                       ctx->port1_tx_core);

        while (!ctx->global_exit) {
                bool did_work = false;
                struct rte_mbuf *egress[COMBINED_DPDK_BATCH_SIZE];
                unsigned count = combined_onvm_dequeue_egress(
                        ctx, egress, COMBINED_DPDK_BATCH_SIZE);
                if (count > 0) {
                        did_work = true;
                        (void)combined_dpdk_tx(ctx, egress, count);
                }
                if (!did_work && ctx->cfg.xsk_poll_mode)
                        usleep(50);
        }

        AFXDP_LOG_INFO("ONVM compatibility TX thread exiting");
        return NULL;
}
