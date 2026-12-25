/* SPDX-License-Identifier: BSD-3-Clause */
#ifndef _ONVM_COMBINED_CONTROL_H_
#define _ONVM_COMBINED_CONTROL_H_

#include "onvm_afxdp_types.h"
#include "onvm_common.h"

/* Port-1 threads that read ONVM NF rings: 0 = RX (ingress/A2O), 1 = TX (egress). */
#define COMBINED_ONVM_DATAPATH_THREADS 2

int combined_onvm_control_init(struct afxdp_manager_ctx *ctx);
void combined_onvm_datapath_online(struct afxdp_manager_ctx *ctx, unsigned thread);
void combined_onvm_datapath_offline(struct afxdp_manager_ctx *ctx, unsigned thread);

/* One plain store per loop iteration; see stop_nf. */
static inline void
combined_onvm_datapath_quiescent(struct afxdp_manager_ctx *ctx, uint64_t *epoch) {
        if (epoch)
                __atomic_store_n(epoch, *epoch + 1, __ATOMIC_RELEASE);
        (void)ctx;
}
uint64_t *combined_onvm_datapath_epoch(struct afxdp_manager_ctx *ctx, unsigned thread);
int combined_onvm_launch_and_wait(struct afxdp_manager_ctx *ctx);
void combined_onvm_control_step(struct afxdp_manager_ctx *ctx);
bool combined_onvm_service_ready(struct afxdp_manager_ctx *ctx,
                                 uint16_t service_id);
unsigned combined_onvm_service_capacity(struct afxdp_manager_ctx *ctx,
                                        uint16_t service_id);
/* Consumes every input mbuf; unsent packets are freed before return. */
unsigned combined_onvm_enqueue_service(struct afxdp_manager_ctx *ctx,
                                       uint16_t service_id,
                                       struct rte_mbuf **pkts, unsigned count);
unsigned combined_onvm_enqueue_ingress(struct afxdp_manager_ctx *ctx,
                                       struct rte_mbuf **pkts, unsigned count);
unsigned combined_onvm_dequeue_egress(struct afxdp_manager_ctx *ctx,
                                      struct rte_mbuf **pkts, unsigned max_count);
void combined_onvm_print_stats(const struct afxdp_manager_ctx *ctx, bool json);
void combined_onvm_control_cleanup(struct afxdp_manager_ctx *ctx);

#endif
