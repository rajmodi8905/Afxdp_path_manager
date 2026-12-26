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
    RX ring, exposes each frame through its permanent pinned rte_mbuf,
    and hands it to NFs via rte_ring. The reverse path guards the mbuf
    and submits its original UMEM data address to the AF_XDP TX ring.
    Both paths transfer ownership without copying packet payloads.

    Data flow:
      RX: NIC Port 1 -> XDP -> AF_XDP Socket 1 RX Ring
              -> combined_dpdk_rx() exposes the frame's pinned rte_mbuf
              -> rte_ring enqueue to NF rx_q

      TX: NF tx_q -> rte_ring dequeue
              -> combined_dpdk_tx() submits the mbuf's UMEM frame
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
         * Zero copy: there is no separate mbuf pool any more. The ONVM packet
         * pool (PKTMBUF_POOL_NAME, looked up by stock NFs) is the Slice-B
         * pinned frame pool: every mbuf is one UMEM frame. Port-1 RX hands
         * frames to NFs as their own mbufs and Port-1 TX transmits them.
         */
        if (!ctx->xsk_socket_dpdk || !ctx->xsk_socket_dpdk->frame_pool) {
                AFXDP_LOG_ERR("zero-copy Port 1 requires the Slice-B frame pool");
                return -EINVAL;
        }
        ctx->dpdk_mempool = ctx->xsk_socket_dpdk->frame_pool;
        AFXDP_LOG_INFO("Combined DPDK wrapper initialized (zero copy):");
        AFXDP_LOG_INFO("  ONVM packet pool '%s' = Slice-B UMEM frames (%u mbufs)",
                       ctx->dpdk_mempool->name, ctx->dpdk_mempool->size);
        return 0;
}

/*****************************************************************************
 *  Packet I/O
 *****************************************************************************/

/*
 * Replace RX descriptors already consumed (fill_refill_debt), never more:
 * frames handed to the kernel then stay within the RX ring size. Called on
 * every RX-loop pass: with zero copy, frames held by NFs can leave Pool B
 * briefly empty, and a refill that only ran after a successful RX would
 * never run again once the Fill ring drained.
 */
static void
combined_dpdk_refill(struct afxdp_socket_info *xsk) {
        struct xsk_ring_prod *fq = AFXDP_XSK_FQ(xsk);
        uint64_t frames[AFXDP_RX_BATCH_SIZE];
        uint32_t idx_fq = 0;
        uint32_t want = xsk->fill_refill_debt;
        uint32_t allocated;

        afxdp_fill_wakeup(xsk);
        if (want == 0)
                return;
#if AFXDP_FILL_REFILL_MIN > 1
        if (want < AFXDP_FILL_REFILL_MIN)
                return;
#endif
        if (want > AFXDP_FILL_REFILL_BATCH)
                want = AFXDP_FILL_REFILL_BATCH;
#ifdef AFXDP_PROFILE_INGRESS
        uint32_t requested = want;
#endif
        if (xsk_prod_nb_free(fq, want) < want)
                want = xsk_prod_nb_free(fq, want);
        if (want == 0) {
                AFXDP_INGRESS_REFILL(xsk, fq, requested, 0, UINT32_MAX);
                return;
        }
        allocated = afxdp_alloc_umem_frames(xsk, frames, want);
        if (allocated == 0) {
                AFXDP_INGRESS_REFILL(xsk, fq, requested, 0, UINT32_MAX);
                return;
        }
        if (xsk_ring_prod__reserve(fq, allocated, &idx_fq) != allocated) {
                (void)afxdp_free_umem_frames(xsk, frames, allocated);
                AFXDP_COUNTER_INC(&xsk->stats, fill_exhausted);
                AFXDP_INGRESS_REFILL(xsk, fq, requested, 0, UINT32_MAX);
                return;
        }
        for (uint32_t i = 0; i < allocated; i++) {
                (void)afxdp_frame_transition(xsk, frames[i],
                                             AFXDP_FRAME_ALLOCATED,
                                             AFXDP_FRAME_FILL);
                *xsk_ring_prod__fill_addr(fq, idx_fq + i) = frames[i];
        }
        xsk_ring_prod__submit(fq, allocated);
        xsk->fill_refill_debt -= allocated;
        AFXDP_COUNTER_ADD(&xsk->stats, fill_submitted, allocated);
        AFXDP_DEMAND_AUX(allocated);
        AFXDP_INGRESS_REFILL(xsk, fq, requested, allocated, UINT32_MAX);
}

uint16_t
combined_dpdk_rx(struct afxdp_manager_ctx *ctx,
                 struct rte_mbuf **bufs, uint16_t max_pkts) {
        struct afxdp_socket_info *xsk = ctx->xsk_socket_dpdk;
        uint32_t idx_rx = 0;
        uint16_t rcvd_out = 0;
        uint64_t rx_bytes = 0;
        unsigned int rcvd;

        if (max_pkts > COMBINED_DPDK_BATCH_SIZE)
                max_pkts = COMBINED_DPDK_BATCH_SIZE;

        combined_dpdk_refill(xsk);
        rcvd = xsk_ring_cons__peek(&xsk->rx, max_pkts, &idx_rx);
        AFXDP_INGRESS_RX_BURST(xsk, idx_rx, rcvd, max_pkts);
        if (rcvd == 0)
                return 0;

        /* Zero copy: each RX frame goes to ONVM as its own pinned mbuf.
         * Only mbuf metadata is written; the payload stays in place. */
        for (unsigned int i = 0; i < rcvd; i++) {
                const struct xdp_desc *desc =
                        xsk_ring_cons__rx_desc(&xsk->rx, idx_rx + i);
                uint64_t addr = desc->addr;
                uint32_t len  = desc->len;
                uint64_t frame_base;
                struct rte_mbuf *m = afxdp_frame_mbuf(xsk, addr);

                (void)afxdp_frame_transition(xsk, addr, AFXDP_FRAME_FILL,
                                             AFXDP_FRAME_DPDK_OWNED);
                if (unlikely(!m || len == 0 ||
                             !afxdp_umem_addr_to_frame(addr, &frame_base) ||
                             addr - frame_base + len > m->buf_len)) {
                        afxdp_free_umem_frame(xsk, addr);
                        AFXDP_COUNTER_INC(&xsk->stats, rx_dropped);
                        continue;
                }
                rte_pktmbuf_reset(m);
                m->data_off = (uint16_t)(addr - frame_base);
                m->data_len = (uint16_t)len;
                m->pkt_len = len;
                m->port = 1;
                {
                        struct onvm_pkt_meta *meta = onvm_get_pkt_meta(m);
                        memset(meta, 0, sizeof(*meta));
                        meta->action = ONVM_NF_ACTION_NEXT;
                        /* Ingress enqueues directly to the first service. */
                        meta->chain_index = 1;
                }
                bufs[rcvd_out++] = m;
                rx_bytes += len;
        }

        xsk_ring_cons__release(&xsk->rx, rcvd);
        AFXDP_COUNTER_ADD(&xsk->stats, rx_packets, rcvd_out);
        AFXDP_COUNTER_ADD(&xsk->stats, rx_bytes, rx_bytes);
        AFXDP_COUNTER_ADD(&xsk->stats, zc_rx_packets, rcvd_out);
        AFXDP_INGRESS_DEBT_ADD(xsk, rcvd);
        xsk->fill_refill_debt += rcvd;
        combined_dpdk_refill(xsk);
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
        unsigned int reserved;
        uint64_t tx_bytes = 0;

        if (nb_pkts == 0)
                return 0;

        /* Zero copy: transmit each mbuf's own UMEM frame (Slice B from Port-1
         * RX, Slice A from A2O). Consumes every input mbuf exactly once. An
         * mbuf that is not a UMEM frame's own mbuf is refused, never copied. */
        for (unsigned int i = 0; i < nb_pkts; i++) {
                struct rte_mbuf *m = bufs[i];
                uint64_t addr;

                if (i >= COMBINED_DPDK_BATCH_SIZE ||
                    afxdp_zc_mbuf_to_frame(xsk, m, &addr) != 0) {
                        if (i < COMBINED_DPDK_BATCH_SIZE)
                                AFXDP_COUNTER_INC(&xsk->stats,
                                                  unsupported_mbuf);
                        rte_pktmbuf_free(m);
                        AFXDP_COUNTER_INC(&xsk->stats, tx_dropped);
                        continue;
                }
                /* final L2 reflection, in place */
                (void)afxdp_reflect_eth_frame(
                        xsk_umem__get_data(xsk->umem->buffer, addr),
                        m->data_len);
                frames[prepared] = addr;
                lengths[prepared] = m->data_len;
                prepared++;
        }
        if (prepared == 0)
                return 0;

        reserved = xsk_prod_nb_free(&xsk->tx, prepared);
        if (reserved > prepared)
                reserved = prepared;
        if (reserved > 0 &&
            xsk_ring_prod__reserve(&xsk->tx, reserved, &idx_tx) != reserved)
                reserved = 0;
        AFXDP_INGRESS_TX_BATCH(xsk, reserved, prepared);
        for (uint16_t i = 0; i < reserved; i++) {
                struct xdp_desc *tx_desc =
                        xsk_ring_prod__tx_desc(&xsk->tx, idx_tx + i);
                (void)afxdp_frame_transition(xsk, frames[i],
                                             AFXDP_FRAME_DPDK_OWNED,
                                             AFXDP_FRAME_TX);
                tx_desc->addr = frames[i];
                tx_desc->len = lengths[i];
                tx_bytes += lengths[i];
        }
        if (reserved > 0) {
                xsk_ring_prod__submit(&xsk->tx, reserved);
                __atomic_fetch_add(&xsk->outstanding_tx, reserved,
                                   __ATOMIC_RELAXED);
                AFXDP_COUNTER_ADD(&xsk->stats, tx_packets, reserved);
                AFXDP_COUNTER_ADD(&xsk->stats, tx_bytes, tx_bytes);
                AFXDP_COUNTER_ADD(&xsk->stats, zc_tx_packets, reserved);
        }
        if (reserved < prepared) {
                /* TX ring full: the frames go home (Pool A or B). */
                (void)afxdp_free_umem_frames(xsk, &frames[reserved],
                                              prepared - reserved);
                AFXDP_COUNTER_ADD(&xsk->stats, tx_dropped,
                                  prepared - reserved);
        }
        afxdp_complete_tx(xsk);
        return reserved;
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
        uint64_t *epoch = combined_onvm_datapath_epoch(ctx, 0);
        combined_onvm_datapath_online(ctx, 0);

        AFXDP_DEMAND_BEGIN(demand, "port1-rx", "compat-rx", -1,
                           ctx->port1_rx_core);
        while (!ctx->global_exit) {
                AFXDP_DEMAND_TICK(demand);
                combined_onvm_datapath_quiescent(ctx, epoch);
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
                        /* Timeouts still need to service refill debt. */
                        if (poll_ret > 0 && fd_count == 2 && (fds[1].revents & POLLIN))
                                crosschain_drain_eventfd(fds[1].fd);
                }

                if (ipc_first) {
                        AFXDP_DEMAND_COUNT(crosschain_import_a2o(
                                ctx, AFXDP_IPC_BURST));
                }
                {
                        uint16_t nb_rx = combined_dpdk_rx(
                                ctx, bufs, COMBINED_DPDK_BATCH_SIZE);
                        AFXDP_DEMAND_MOVED(nb_rx);
                        if (nb_rx > 0)
                                (void)combined_onvm_enqueue_ingress(
                                        ctx, bufs, nb_rx);
                }
                if (!ipc_first)
                        AFXDP_DEMAND_COUNT(crosschain_import_a2o(
                                ctx, AFXDP_IPC_BURST));
                ipc_first = !ipc_first;
        }
        AFXDP_DEMAND_END(demand);

        combined_onvm_datapath_offline(ctx, 0);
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
        uint64_t *epoch = combined_onvm_datapath_epoch(ctx, 1);
        combined_onvm_datapath_online(ctx, 1);

        /* Packets are counted where ONVM NF TX rings are dequeued, in
         * combined_onvm_dequeue_egress (also the O2A crossing exporter). */
        AFXDP_DEMAND_BEGIN(demand, "port1-tx", "compat-tx", -1,
                           ctx->port1_tx_core);
        while (!ctx->global_exit) {
                AFXDP_DEMAND_TICK(demand);
                combined_onvm_datapath_quiescent(ctx, epoch);
                bool did_work = false;
                struct rte_mbuf *egress[COMBINED_DPDK_BATCH_SIZE];
                unsigned count = combined_onvm_dequeue_egress(
                        ctx, egress, COMBINED_DPDK_BATCH_SIZE);
                if (count > 0) {
                        did_work = true;
                        (void)combined_dpdk_tx(ctx, egress, count);
                } else {
                        /* Zero copy: reclaim completed frames (they may
                         * belong to Slice A) even while egress is idle;
                         * in zero-copy mode without a kick, since
                         * combined_dpdk_tx kicked when it submitted. */
                        afxdp_complete_tx_idle(ctx->xsk_socket_dpdk);
                }
                if (!did_work && ctx->cfg.xsk_poll_mode)
                        usleep(50);
        }
        AFXDP_DEMAND_END(demand);

        combined_onvm_datapath_offline(ctx, 1);
        AFXDP_LOG_INFO("ONVM compatibility TX thread exiting");
        return NULL;
}
