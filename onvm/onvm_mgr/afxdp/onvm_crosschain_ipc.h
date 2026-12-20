#ifndef _ONVM_CROSSCHAIN_IPC_H_
#define _ONVM_CROSSCHAIN_IPC_H_

#include "onvm_afxdp_types.h"

#include <rte_mbuf.h>
#include <rte_mempool.h>
#include <rte_ring.h>

enum crosschain_direction {
        CROSSCHAIN_AFXDP_TO_ONVM = 0,
        CROSSCHAIN_ONVM_TO_AFXDP = 1,
};

enum crosschain_owner_slice {
        CROSSCHAIN_OWNER_SLICE_A = 0,
        /* Zero-copy O2A may carry a Slice-B frame (received on Port 1). */
        CROSSCHAIN_OWNER_SLICE_B = 1,
};

struct crosschain_desc {
        uint64_t data_addr;
        uint32_t len;
        uint16_t source_stage;
        uint16_t target_stage;
        uint8_t direction;
        uint8_t origin_port;
        uint8_t hop_count;
        uint8_t owner_slice;
        uint32_t flags;
        uint32_t reserved;
};

struct crosschain_rule {
        bool enabled;
        uint16_t source_stage;
        uint16_t target_stage;
};

struct crosschain_stats {
        /* Stage 11 benchmark contract: completed target-runtime handoffs. */
        uint64_t dpdk_to_afxdp_handoffs;
        uint64_t afxdp_to_dpdk_handoffs;
        uint64_t handoff_packets;
        uint64_t handoff_bytes;
        uint64_t handoff_zero_copy_packets;
        uint64_t handoff_copy_packets;
        uint64_t handoff_copy_bytes;
        uint64_t handoff_failures;
        uint64_t handoff_ring_full;
        uint64_t handoff_no_buffer;
        uint64_t handoff_batch_count;
        uint64_t handoff_batch_packets;

        /* Controlled benchmark-frame subset of the aggregate counters. */
        uint64_t benchmark_dpdk_to_afxdp_handoffs;
        uint64_t benchmark_afxdp_to_dpdk_handoffs;
        uint64_t benchmark_handoff_packets;
        uint64_t benchmark_handoff_bytes;
        uint64_t benchmark_handoff_copy_packets;
        uint64_t benchmark_handoff_copy_bytes;

        /* Transport-detail counters retained for ownership diagnostics. */
        uint64_t a2o_enqueued;
        uint64_t a2o_dequeued;
        uint64_t a2o_bytes;
        uint64_t a2o_ring_full;
        uint64_t a2o_desc_exhausted;
        uint64_t a2o_mbuf_exhausted;
        uint64_t a2o_import_drops;
        uint64_t o2a_enqueued;
        uint64_t o2a_dequeued;
        uint64_t o2a_bytes;
        uint64_t o2a_ring_full;
        uint64_t o2a_desc_exhausted;
        uint64_t o2a_frame_exhausted;
        uint64_t o2a_frame_reserve_blocked;
        uint64_t o2a_import_drops;
        uint64_t malformed_desc;
        uint64_t wrong_owner_slice;
        uint64_t hop_guard_rejects;
        uint64_t a2o_ring_high_water;
        uint64_t o2a_ring_high_water;
        uint64_t shutdown_desc_drained;
        /* Mbufs that are not a UMEM frame's own mbuf (or not in a
         * one-descriptor shape) at the O2A boundary. */
        uint64_t unsupported_mbuf;
};

struct crosschain_ipc_ctx {
        struct rte_ring *afxdp_to_onvm;
        struct rte_ring *onvm_to_afxdp;
        struct rte_mempool *desc_pool;
        int a2o_eventfd;
        int o2a_eventfd;
        struct crosschain_rule a2o_rule;
        struct crosschain_rule o2a_rule;
        enum crosschain_mode mode;
        /* Control experiment only (AFXDP_CROSSING_COPY=1): the importer
         * copies each packet into a fresh frame of the destination port's
         * slice and frees the source frame, as a design with one buffer pool
         * per port would. Everything else on the path is unchanged. */
        bool copy_crossing;
        struct crosschain_stats stats;
};

int crosschain_ipc_init(struct afxdp_manager_ctx *ctx);
void crosschain_ipc_cleanup(struct afxdp_manager_ctx *ctx);

bool crosschain_should_a2o(const struct afxdp_manager_ctx *ctx,
                           uint16_t native_position,
                           const struct afxdp_pkt_holder *pkt);
bool crosschain_should_o2a(const struct afxdp_manager_ctx *ctx,
                           uint16_t service_id,
                           const struct rte_mbuf *pkt);

unsigned crosschain_a2o_export_capacity(const struct afxdp_manager_ctx *ctx);
unsigned crosschain_o2a_export_capacity(const struct afxdp_manager_ctx *ctx);

/*
 * Consumes every holder passed in. On success the IPC ring owns its Slice-A
 * frame; on failure the frame is reclaimed. Every holder is returned before
 * this function returns, so callers must not reuse any input pointer.
 */
unsigned crosschain_export_a2o(struct afxdp_manager_ctx *ctx,
                               uint16_t source_position,
                               struct afxdp_pkt_holder **pkts,
                               unsigned count);

unsigned crosschain_import_a2o(struct afxdp_manager_ctx *ctx,
                               unsigned budget);

/*
 * Consumes every mbuf passed in. On success the payload is represented by one
 * IPC-owned Slice-A frame; every failure path frees the source mbuf and any
 * temporary descriptor/frame. Callers must not reuse any input pointer.
 */
unsigned crosschain_export_o2a(struct afxdp_manager_ctx *ctx,
                               uint16_t source_service,
                               struct rte_mbuf **pkts,
                               unsigned count);

unsigned crosschain_import_o2a(struct afxdp_manager_ctx *ctx,
                               unsigned budget);

void crosschain_drain_eventfd(int event_fd);
void crosschain_print_stats(const struct afxdp_manager_ctx *ctx, bool json);
const char *crosschain_mode_name(enum crosschain_mode mode);

#endif
