/*********************************************************************
 *                     openNetVM
 *              https://sdnfv.github.io
 *
 *   BSD LICENSE
 *
 *   Copyright(c)
 *            2015-2019 George Washington University
 *            2015-2019 University of California Riverside
 *            2010-2019 Intel Corporation. All rights reserved.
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
                                 onvm_pkt_common.c

            This file contains all functions related to receiving or
            transmitting packets.

******************************************************************************/

#include "onvm_pkt_common.h"
#include <errno.h>

/**********************Internal Functions Prototypes**************************/

/*
 * Function to enqueue a packet on one port's queue.
 *
 * Inputs : a pointer to the tx queue responsible
 *          the number of the port
 *          a pointer to the packet
 *
 */
static inline void
onvm_pkt_enqueue_port(struct queue_mgr *tx_mgr, uint16_t port, struct rte_mbuf *buf);

/*
 * Function to process a single packet.
 *
 * Inputs : a pointer to the tx queue responsible
 *          a pointer to the packet
 *          a pointer to the NF involved
 *
 */
static inline void
onvm_pkt_process_next_action(struct queue_mgr *tx_mgr, struct rte_mbuf *pkt, struct onvm_nf *nf);

/*
 * Helper function to drop a packet.
 *
 * Input : a pointer to the packet
 *
 * Ouput : an error code
 *
 */
static int
onvm_pkt_drop(struct rte_mbuf *pkt, struct onvm_nf *nf);

#ifndef XPM_TEST_POINT
#define XPM_TEST_POINT(n) do { } while (0)
#endif

/*
 * XPM deferred drop (frame recovery, zero copy).
 *
 * An NF must never return a UMEM frame to its home pool itself. Clearing the
 * owner tag and then freeing leaves a window in which a killed NF has
 * untagged an unreturned frame (a leak); freeing and then clearing leaves one
 * in which a free frame still carries the dead NF's tag, so the recovery sweep
 * would return it a second time. Instead, while the manager's frame-recovery
 * memzone exists, a dropped packet keeps its owner tag, waits in this
 * process-private buffer, and is published on the NF's own tx_q with action
 * DROP. The manager, which consumes every tx_q, clears the tag and frees it.
 * At every point a frame is therefore either tagged with this NF and on no
 * ring (the recovery sweep frees it once) or published on the tx_q (the
 * manager's drain frees it once).
 */
#ifndef XPM_DROP_BUF_SIZE
#define XPM_DROP_BUF_SIZE 1024
#endif
struct xpm_drop_buf {
        uint16_t count;
        struct rte_mbuf *pkts[XPM_DROP_BUF_SIZE];
};
static struct xpm_drop_buf xpm_drop_bufs[MAX_NFS];
static int xpm_deferred_drop;
static rte_atomic16_t xpm_drop_shutdown = RTE_ATOMIC16_INIT(0);

void
onvm_pkt_set_deferred_drop(int enabled) {
        xpm_deferred_drop = enabled;
}

void
onvm_pkt_stop_deferred_drop_wait(void) {
        rte_atomic16_set(&xpm_drop_shutdown, 1);
}

/* Publish this NF's pending drops on its tx_q. With must_make_room, wait
 * for space while the process is running. The manager may already have
 * stopped draining tx_q when it signals its NFs during shutdown. */
static void
xpm_flush_drops(struct onvm_nf *nf, int must_make_room) {
        struct xpm_drop_buf *b = &xpm_drop_bufs[nf->instance_id];

        while (b->count > 0) {
                unsigned n;

                XPM_TEST_POINT(2);
                n = rte_ring_enqueue_burst(nf->tx_q, (void **)b->pkts, b->count, NULL);
                XPM_TEST_POINT(3);
                if (n > 0) {
                        memmove(b->pkts, b->pkts + n, (b->count - n) * sizeof(b->pkts[0]));
                        b->count -= n;
                }
                if (!must_make_room || b->count < XPM_DROP_BUF_SIZE ||
                    rte_atomic16_read(&xpm_drop_shutdown))
                        break;
                rte_pause();
        }
}

void
onvm_pkt_flush_drops(struct onvm_nf *nf) {
        if (xpm_deferred_drop && nf != NULL && nf->tx_q != NULL && nf->instance_id < MAX_NFS)
                xpm_flush_drops(nf, 0);
}

int
onvm_pkt_drop_from_nf(struct rte_mbuf *pkt, struct onvm_nf *nf) {
        return onvm_pkt_drop(pkt, nf);
}

/**********************************Interfaces*********************************/

void
onvm_pkt_process_tx_batch(struct queue_mgr *tx_mgr, struct rte_mbuf *pkts[], uint16_t tx_count, struct onvm_nf *nf) {
        uint16_t i;
        struct onvm_pkt_meta *meta;
        struct packet_buf *out_buf;

        if (tx_mgr == NULL || pkts == NULL || nf == NULL)
                return;

        for (i = 0; i < tx_count; i++) {
                meta = (struct onvm_pkt_meta *)&(((struct rte_mbuf *)pkts[i])->udata64);
                meta->src = nf->instance_id;
                if (meta->action == ONVM_NF_ACTION_DROP) {
                        // if the packet is drop, then <return value> is 0
                        // and !<return value> is 1.
                        nf->stats.act_drop++;
                        nf->stats.tx += !onvm_pkt_drop(pkts[i], nf);
                } else if (meta->action == ONVM_NF_ACTION_NEXT) {
                        /* Resolve the default or flow-specific service chain. */
                        nf->stats.act_next++;
                        onvm_pkt_process_next_action(tx_mgr, pkts[i], nf);
                } else if (meta->action == ONVM_NF_ACTION_TONF) {
                        nf->stats.act_tonf++;
                        onvm_pkt_enqueue_nf(tx_mgr, meta->destination, pkts[i], nf);
                } else if (meta->action == ONVM_NF_ACTION_OUT) {
                        if (tx_mgr->mgr_type_t != MGR) {
                                nf->stats.act_out++;
                                out_buf = tx_mgr->to_tx_buf;
                                out_buf->buffer[out_buf->count++] = pkts[i];
                                if (out_buf->count == PACKET_READ_SIZE) {
                                        onvm_pkt_enqueue_tx_thread(out_buf, nf);
                                }
                        } else {
                                onvm_pkt_enqueue_port(tx_mgr, meta->destination, pkts[i]);
                        }
                } else {
                        printf("ERROR invalid action : this shouldn't happen.\n");
                        onvm_pkt_drop(pkts[i], nf);
                }
        }
}

void
onvm_pkt_flush_all_nfs(struct queue_mgr *tx_mgr, struct onvm_nf *source_nf) {
        uint16_t i;

        if (tx_mgr == NULL)
                return;

        for (i = 0; i < MAX_NFS; i++)
                onvm_pkt_flush_nf_queue(tx_mgr, i, source_nf);
}

void
onvm_pkt_flush_nf_queue(struct queue_mgr *tx_mgr, uint16_t nf_id, struct onvm_nf *source_nf) {
        uint16_t i;
        struct onvm_nf *nf;
        struct packet_buf *nf_buf;

        if (tx_mgr == NULL)
                return;

        nf_buf = &tx_mgr->nf_rx_bufs[nf_id];
        if (nf_buf->count == 0)
                return;

        nf = &nfs[nf_id];

        /* Destination stopped since the packets were buffered (it died or is
         * being replaced): drop them now. Keeping them would pin their frames
         * for good, since a restarted NF gets a new instance id (XPM). */
        if (!onvm_nf_is_valid(nf)) {
                for (i = 0; i < nf_buf->count; i++)
                        onvm_pkt_drop(nf_buf->buffer[i], source_nf);
                if (source_nf != NULL)
                        source_nf->stats.tx_drop += nf_buf->count;
                nf_buf->count = 0;
                return;
        }

        if (rte_ring_enqueue_bulk(nf->rx_q, (void **)nf_buf->buffer, nf_buf->count, NULL) == 0) {
                for (i = 0; i < nf_buf->count; i++) {
                        onvm_pkt_drop(nf_buf->buffer[i], source_nf);
                }
                nf->stats.rx_drop += nf_buf->count;
                if (source_nf != NULL)
                        source_nf->stats.tx_drop += nf_buf->count;
        } else {
                nf->stats.rx += nf_buf->count;
                if (source_nf != NULL)
                        source_nf->stats.tx += nf_buf->count;
        }
        nf_buf->count = 0;
}

void
onvm_pkt_enqueue_nf(struct queue_mgr *tx_mgr, uint16_t dst_service_id, struct rte_mbuf *pkt,
                    struct onvm_nf *source_nf) {
        struct onvm_nf *nf;
        uint16_t dst_instance_id;
        struct packet_buf *nf_buf;

        if (tx_mgr == NULL || pkt == NULL)
                return;

        // map service to instance and check one exists
        dst_instance_id = onvm_sc_service_to_nf_map(dst_service_id, pkt);
        if (dst_instance_id == 0) {
                onvm_pkt_drop(pkt, source_nf);
                if (source_nf != NULL)
                        source_nf->stats.tx_drop++;
                return;
        }

        // Ensure destination NF is running and ready to receive packets
        nf = &nfs[dst_instance_id];
        if (!onvm_nf_is_valid(nf)) {
                onvm_pkt_drop(pkt, source_nf);
                if (source_nf != NULL)
                        source_nf->stats.tx_drop++;
                return;
        }

        nf_buf = &tx_mgr->nf_rx_bufs[dst_instance_id];
        nf_buf->buffer[nf_buf->count++] = pkt;
        if (nf_buf->count == PACKET_READ_SIZE) {
                onvm_pkt_flush_nf_queue(tx_mgr, dst_instance_id, source_nf);
        }
}

void
onvm_pkt_flush_port_queue(struct queue_mgr *tx_mgr, uint16_t port) {
        uint16_t i, sent;
        volatile struct tx_stats *tx_stats;
        struct packet_buf *port_buf;

        if (tx_mgr == NULL || tx_mgr->mgr_type_t != MGR)
                return;

        port_buf = &tx_mgr->tx_thread_info->port_tx_bufs[port];
        if (port_buf->count == 0)
                return;

        tx_stats = &(ports->tx_stats);
        sent = rte_eth_tx_burst(port, tx_mgr->id, port_buf->buffer, port_buf->count);
        if (unlikely(sent < port_buf->count)) {
                for (i = sent; i < port_buf->count; i++) {
                        onvm_pkt_drop(port_buf->buffer[i], NULL); /* manager side */
                }
                tx_stats->tx_drop[port] += (port_buf->count - sent);
        }
        tx_stats->tx[port] += sent;

        port_buf->count = 0;
}

void
onvm_pkt_enqueue_tx_thread(struct packet_buf *pkt_buf, struct onvm_nf *nf) {
        uint16_t i;

        if (pkt_buf->count == 0)
                return;

        if (unlikely(pkt_buf->count > 0 &&
                     rte_ring_enqueue_bulk(nf->tx_q, (void **)pkt_buf->buffer, pkt_buf->count, NULL) == 0)) {
                nf->stats.tx_drop += pkt_buf->count;
                for (i = 0; i < pkt_buf->count; i++)
                        onvm_pkt_drop(pkt_buf->buffer[i], nf);
        } else {
                nf->stats.tx += pkt_buf->count;
        }
        pkt_buf->count = 0;
}

/****************************Internal functions*******************************/

inline static void
onvm_pkt_enqueue_port(struct queue_mgr *tx_mgr, uint16_t port, struct rte_mbuf *buf) {
        struct packet_buf *port_buf;

        if (tx_mgr == NULL || buf == NULL || !ports->init[port])
                return;

        port_buf = &tx_mgr->tx_thread_info->port_tx_bufs[port];
        port_buf->buffer[port_buf->count++] = buf;
        if (port_buf->count == PACKET_READ_SIZE) {
                onvm_pkt_flush_port_queue(tx_mgr, port);
        }
}

inline static void
onvm_pkt_process_next_action(struct queue_mgr *tx_mgr, struct rte_mbuf *pkt, struct onvm_nf *nf) {
        if (tx_mgr == NULL || pkt == NULL || nf == NULL)
                return;

        struct onvm_flow_entry *flow_entry;
        struct onvm_service_chain *sc;
        struct onvm_pkt_meta *meta = onvm_get_pkt_meta(pkt);
        int ret;

        /* XPM publishes a default chain but no SDN flow table. */
        ret = xpm_deferred_drop ? -ENOENT : onvm_flow_dir_get_pkt(pkt, &flow_entry);
        if (ret >= 0) {
                sc = flow_entry->sc;
                meta->action = onvm_sc_next_action(sc, pkt);
                meta->destination = onvm_sc_next_destination(sc, pkt);
        } else {
                meta->action = onvm_sc_next_action(default_chain, pkt);
                meta->destination = onvm_sc_next_destination(default_chain, pkt);
        }

        /* Publish the new chain position before handing ownership onward. */
        if (meta->chain_index < UINT8_MAX)
                meta->chain_index++;
        switch (meta->action) {
                case ONVM_NF_ACTION_DROP:
                        // if the packet is drop, then <return value> is 0
                        // and !<return value> is 1.
                        nf->stats.act_drop += !onvm_pkt_drop(pkt, nf);
                        break;
                case ONVM_NF_ACTION_TONF:
                        nf->stats.act_tonf++;
                        onvm_pkt_enqueue_nf(tx_mgr, meta->destination, pkt, nf);
                        break;
                case ONVM_NF_ACTION_OUT:
                        nf->stats.act_out++;
                        onvm_pkt_enqueue_port(tx_mgr, meta->destination, pkt);
                        break;
                default:
                        break;
        }
}

/*******************************Helper function*******************************/

static int
onvm_pkt_drop(struct rte_mbuf *pkt, struct onvm_nf *nf) {
        if (pkt == NULL)
                return 0;
        if (xpm_deferred_drop && nf != NULL && nf->tx_q != NULL && nf->instance_id < MAX_NFS) {
                struct xpm_drop_buf *b = &xpm_drop_bufs[nf->instance_id];

                /* Keep the owner tag: until the tx_q publishes it, this NF
                 * still holds the frame and the recovery sweep can find it. */
                onvm_get_pkt_meta(pkt)->action = ONVM_NF_ACTION_DROP;
                if (b->count == XPM_DROP_BUF_SIZE) {
                        xpm_flush_drops(nf, 1);
                        /* Shutdown interrupted a wait on a full ring. The
                         * manager's owner sweep will find this tagged frame. */
                        if (b->count == XPM_DROP_BUF_SIZE)
                                return 1;
                }
                b->pkts[b->count++] = pkt;
                XPM_TEST_POINT(1);
                return 1;
        }
        onvm_get_pkt_meta(pkt)->owner = 0; /* no NF holds it any more */
        rte_pktmbuf_free(pkt);
        return 1;
}
