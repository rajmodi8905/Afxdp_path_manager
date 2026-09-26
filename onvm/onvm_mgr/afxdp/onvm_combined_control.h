#ifndef _ONVM_COMBINED_CONTROL_H_
#define _ONVM_COMBINED_CONTROL_H_

#include "onvm_afxdp_types.h"
#include "onvm_common.h"

int combined_onvm_control_init(struct afxdp_manager_ctx *ctx);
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
