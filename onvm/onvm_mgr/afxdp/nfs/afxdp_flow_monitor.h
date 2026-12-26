/* SPDX-License-Identifier: BSD-3-Clause */
/*
 * flow_monitor — native AF_XDP monitoring NF (experiment E5).
 *
 * Counts every frame and keeps per-flow packet/byte counters for IPv4
 * TCP/UDP 5-tuples (afxdp_flow_monitor_table.h), then forwards the frame to
 * the next NF unchanged. At NF thread exit it prints one JSON line
 * {"native_monitor":<chain position>,...} that the harness audits.
 */
#ifndef _AFXDP_FLOW_MONITOR_H_
#define _AFXDP_FLOW_MONITOR_H_

#include "../onvm_afxdp_types.h"

int afxdp_flow_monitor_handler(struct afxdp_pkt_holder *pkt, struct afxdp_nf *nf);

/* Register once; umem_buffer is the base of the shared UMEM area. */
int afxdp_flow_monitor_register(void *umem_buffer);

#endif /* _AFXDP_FLOW_MONITOR_H_ */
