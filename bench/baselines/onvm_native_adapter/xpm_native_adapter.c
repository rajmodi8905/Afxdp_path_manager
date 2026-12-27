/* SPDX-License-Identifier: BSD-3-Clause
 *
 * XPM side of the P4 adapter. Compiled with XPM's own headers and linked
 * with XPM's unmodified native NF registry (onvm_afxdp_nf_registry.c) and
 * native NF sources (nfs/afxdp_simple_forward.c, nfs/afxdp_flow_monitor.c).
 * See xpm_native_adapter.h.
 *
 * Per packet this file does exactly the native work of one XPM native NF
 * thread (onvm_afxdp.c, afxdp_native_nf_thread):
 *   1. afxdp_bench_increment_hop(): for the reserved benchmark EtherType and
 *      magic only, increment the hop counter; a saturated counter drops.
 *   2. the registered handler, with XPM's simple_forward fast path
 *      (handler == afxdp_simple_forward_handler -> action NEXT).
 * XPM's version of step 1 is a static function of the manager; it reads the
 * frame through ctx->xsk_socket->umem->buffer + desc.umem_addr. The copy
 * below reads it through umem_base + desc.umem_addr and is otherwise the
 * same statement sequence (test_adapter.c checks its behaviour case by case).
 *
 * What is NOT copied from XPM: its per-packet relaxed atomic counter
 * increments. A stage here has a single owner thread, so plain counters are
 * used; this favours the competitor.
 */
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "onvm_afxdp_nf_registry.h"
#include "onvm_afxdp_pkt_helper.h"
#include "nfs/afxdp_simple_forward.h"
#include "nfs/afxdp_flow_monitor.h"
#include "bench_packet.h"

#include "xpm_native_adapter.h"

_Static_assert(XPM_NATIVE_DROP == AFXDP_NF_ACTION_DROP, "verdict mismatch");
_Static_assert(XPM_NATIVE_NEXT == AFXDP_NF_ACTION_NEXT, "verdict mismatch");
_Static_assert(XPM_NATIVE_TONF == AFXDP_NF_ACTION_TONF, "verdict mismatch");
_Static_assert(XPM_NATIVE_OUT == AFXDP_NF_ACTION_OUT, "verdict mismatch");

struct xpm_native_stage {
        struct afxdp_nf nf;                  /* XPM's NF instance type      */
        struct afxdp_nf_function_table ftable;
        afxdp_nf_handler_fn handler;
        bool simple_forward;                 /* XPM's fast path applies     */
        uintptr_t umem_base;
        uint64_t umem_len;
        char type[64];
        struct xpm_native_stage_stats stats;
};

int
xpm_native_register_builtin(uintptr_t umem_base) {
        if (afxdp_simple_forward_register() != 0)
                return -1;
        /* flow_monitor reads frames at this base plus the holder's offset. */
        return afxdp_flow_monitor_register((void *)umem_base);
}

struct xpm_native_stage *
xpm_native_stage_open(const char *type_name, uint16_t position,
                      uintptr_t umem_base, uint64_t umem_len) {
        struct afxdp_nf_type *type;
        struct xpm_native_stage *stage;

        if (!type_name || umem_len == 0 || umem_base + umem_len < umem_base)
                return NULL;
        type = afxdp_nf_lookup_type(type_name);
        if (!type || !type->ftable.pkt_handler)
                return NULL;
        stage = calloc(1, sizeof(*stage));
        if (!stage)
                return NULL;
        stage->ftable = type->ftable;
        stage->handler = type->ftable.pkt_handler;
        stage->simple_forward = stage->handler == afxdp_simple_forward_handler;
        stage->umem_base = umem_base;
        stage->umem_len = umem_len;
        strncpy(stage->type, type_name, sizeof(stage->type) - 1);
        stage->nf.nf_id = position;
        stage->nf.chain_position = position;
        stage->nf.function_table = &stage->ftable;
        stage->nf.active = true;
        if (stage->ftable.setup && stage->ftable.setup(&stage->nf) != 0) {
                free(stage);
                return NULL;
        }
        return stage;
}

/* XPM afxdp_bench_increment_hop(), reading the frame at umem_base + addr. */
static inline int
adapter_bench_increment_hop(const struct xpm_native_stage *stage,
                            struct afxdp_pkt_holder *pkt) {
        uint8_t *data;
        uint16_t ether_type;
        uint32_t magic;
        struct bench_hdr *header;

        if (pkt->desc.len < 14u + BENCH_HDR_SIZE)
                return 0;
        data = (uint8_t *)(stage->umem_base + pkt->desc.umem_addr);
        memcpy(&ether_type, data + 12, sizeof(ether_type));
        if (ntohs(ether_type) != BENCH_ETHERTYPE)
                return 0;
        header = (struct bench_hdr *)(void *)(data + 14);
        memcpy(&magic, &header->magic, sizeof(magic));
        if (ntohl(magic) != BENCH_MAGIC)
                return 0;
        if (bench_hdr_increment_hop(header) != 0) {
                pkt->meta.action = AFXDP_NF_ACTION_DROP;
                return -ERANGE;
        }
        return 1;
}

enum xpm_native_verdict
xpm_native_stage_process(struct xpm_native_stage *stage, uint8_t *data,
                         uint32_t len) {
        struct afxdp_pkt_holder holder;
        uintptr_t address = (uintptr_t)data;
        int benchmark;

        stage->stats.packets++;
        stage->stats.bytes += len;
        if (address < stage->umem_base ||
            address - stage->umem_base > stage->umem_len ||
            (uint64_t)len > stage->umem_len - (address - stage->umem_base)) {
                stage->stats.outside_umem++;
                stage->stats.verdict[XPM_NATIVE_DROP]++;
                return XPM_NATIVE_DROP;
        }
        /* The holder is metadata only: UMEM offset, length, action. */
        holder.desc.umem_addr = address - stage->umem_base;
        holder.desc.len = len;
        holder.desc._pad = 0;
        holder.meta.action = AFXDP_NF_ACTION_NEXT;
        holder.meta.chain_index = (uint8_t)stage->nf.chain_position;
        holder.meta.destination = 0;
        holder.meta.flags = 0;

        benchmark = adapter_bench_increment_hop(stage, &holder);
        if (benchmark > 0)
                stage->stats.benchmark_packets++;
        else if (benchmark < 0) {
                stage->stats.hop_failures++;
                holder.meta.action = AFXDP_NF_ACTION_DROP;
        }
        if (holder.meta.action != AFXDP_NF_ACTION_DROP) {
                if (stage->simple_forward)
                        holder.meta.action = AFXDP_NF_ACTION_NEXT;
                else
                        (void)stage->handler(&holder, &stage->nf);
        }
        if (holder.meta.action > AFXDP_NF_ACTION_OUT)
                holder.meta.action = AFXDP_NF_ACTION_DROP;
        stage->stats.verdict[holder.meta.action]++;
        return (enum xpm_native_verdict)holder.meta.action;
}

int
xpm_native_reflect(uint8_t *data, uint32_t len) {
        return afxdp_reflect_eth_frame(data, len) ? 0 : -1;
}

void
xpm_native_stage_stats(const struct xpm_native_stage *stage,
                       struct xpm_native_stage_stats *out) {
        *out = stage->stats;
}

const char *
xpm_native_stage_type(const struct xpm_native_stage *stage) {
        return stage->type;
}

uint16_t
xpm_native_stage_position(const struct xpm_native_stage *stage) {
        return stage->nf.chain_position;
}

void
xpm_native_stage_close(struct xpm_native_stage *stage) {
        if (!stage)
                return;
        if (stage->ftable.teardown)
                stage->ftable.teardown(&stage->nf);
        free(stage);
}
