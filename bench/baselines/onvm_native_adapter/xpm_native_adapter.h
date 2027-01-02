/* SPDX-License-Identifier: BSD-3-Clause
 *
 * P4 competitor: the smallest adapter that lets XPM's native processing
 * functions run in-process inside a stock OpenNetVM NF, directly on the
 * payload of the mbuf the NF already owns.
 *
 * The interface is deliberately three values wide: a data pointer, a length,
 * and a verdict. It contains no XPM, libxdp or DPDK type, so the ONVM host
 * (onvm_native_adapter_nf.c) and the XPM side (xpm_native_adapter.c, which
 * links XPM's unmodified native NF registry and native NF sources) are
 * compiled separately and see only this header.
 *
 * Zero copy: the adapter never copies packet bytes. The XPM-side holder view
 * it builds for each packet carries umem_addr = data - umem_base, which for a
 * DPDK 20.05 AF_XDP PMD port is the frame's byte offset in the UMEM that the
 * PMD registered over the mbuf pool (rte_eth_af_xdp.c get_base_addr()).
 */
#ifndef XPM_NATIVE_ADAPTER_H
#define XPM_NATIVE_ADAPTER_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Values equal XPM's AFXDP_NF_ACTION_* (onvm_afxdp_config.h); a build-time
 * assertion in xpm_native_adapter.c keeps them identical. */
enum xpm_native_verdict {
        XPM_NATIVE_DROP = 0,
        XPM_NATIVE_NEXT = 1,
        XPM_NATIVE_TONF = 2,
        XPM_NATIVE_OUT = 3,
};

struct xpm_native_stage;

/* Single-writer counters, owned by the thread that runs the stage. */
struct xpm_native_stage_stats {
        uint64_t packets;            /* calls to xpm_native_stage_process   */
        uint64_t bytes;
        uint64_t benchmark_packets;  /* reserved benchmark frames, hop added */
        uint64_t hop_failures;       /* benchmark hop counter saturated      */
        uint64_t outside_umem;       /* data not inside the registered region */
        uint64_t verdict[4];         /* by enum xpm_native_verdict           */
};

/* Register XPM's built-in native NF types ("simple_forward", "flow_monitor")
 * through XPM's own registry. flow_monitor reads each frame at umem_base plus
 * its UMEM offset. Idempotent. Returns 0 or -1. */
int xpm_native_register_builtin(uintptr_t umem_base);

/* Open one in-process native stage of a registered XPM native NF type.
 * position: 0-based position of this stage in the native part of the chain.
 * [umem_base, umem_base + umem_len) is the memory region the packet data
 * lives in (for the AF_XDP PMD: the mbuf pool region it registered).
 * Calls the type's setup callback. Returns NULL on error. */
struct xpm_native_stage *xpm_native_stage_open(const char *type_name,
                                               uint16_t position,
                                               uintptr_t umem_base,
                                               uint64_t umem_len);

/* Run the stage on one packet in place: XPM's per-native-NF benchmark hop
 * accounting, then the registered handler (with XPM's simple_forward fast
 * path, exactly as XPM's native NF thread runs it). Returns the verdict.
 * Data outside the registered region is counted and dropped, never copied. */
enum xpm_native_verdict xpm_native_stage_process(struct xpm_native_stage *stage,
                                                 uint8_t *data, uint32_t len);

/* XPM's own egress Ethernet reflection (onvm_afxdp_pkt_helper.h). */
int xpm_native_reflect(uint8_t *data, uint32_t len);

void xpm_native_stage_stats(const struct xpm_native_stage *stage,
                            struct xpm_native_stage_stats *out);
const char *xpm_native_stage_type(const struct xpm_native_stage *stage);
uint16_t xpm_native_stage_position(const struct xpm_native_stage *stage);

/* Calls the type's teardown callback and frees the stage. */
void xpm_native_stage_close(struct xpm_native_stage *stage);

#ifdef __cplusplus
}
#endif

#endif /* XPM_NATIVE_ADAPTER_H */
