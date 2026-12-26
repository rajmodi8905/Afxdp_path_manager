/* SPDX-License-Identifier: BSD-3-Clause */
/*
 * flow_monitor — native AF_XDP monitoring NF (experiment E5); see
 * afxdp_flow_monitor.h. One table per native NF slot, owned by that NF's
 * thread; allocated in setup, reported and freed in teardown.
 */
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>

#include "afxdp_flow_monitor.h"
#include "afxdp_flow_monitor_table.h"
#include "../onvm_afxdp_config.h"
#include "../onvm_afxdp_nf_registry.h"

static uint8_t *monitor_umem;
static struct fm_table *monitor_tables[AFXDP_MAX_NFS];

int
afxdp_flow_monitor_handler(struct afxdp_pkt_holder *pkt, struct afxdp_nf *nf) {
        struct fm_table *table = nf->nf_id < AFXDP_MAX_NFS
                ? monitor_tables[nf->nf_id] : NULL;

        if (table && monitor_umem)
                fm_account(table, monitor_umem + pkt->desc.umem_addr,
                           pkt->desc.len);
        pkt->meta.action = AFXDP_NF_ACTION_NEXT;
        return 0;
}

static int
flow_monitor_setup(struct afxdp_nf *nf) {
        if (nf->nf_id >= AFXDP_MAX_NFS)
                return -1;
        if (!monitor_tables[nf->nf_id])
                monitor_tables[nf->nf_id] = calloc(1, sizeof(struct fm_table));
        return monitor_tables[nf->nf_id] ? 0 : -1;
}

static void
flow_monitor_teardown(struct afxdp_nf *nf) {
        struct fm_table *table;
        char record[FM_RECORD_MAX];
        size_t length;

        if (nf->nf_id >= AFXDP_MAX_NFS || !monitor_tables[nf->nf_id])
                return;
        table = monitor_tables[nf->nf_id];
        /* Native NF threads tear down concurrently: one locked write per
         * record keeps each stage's JSON line intact. */
        length = fm_format_record(table, nf->chain_position, nf->nf_id,
                                  record, sizeof(record));
        flockfile(stdout);
        if (length)
                fwrite(record, 1, length, stdout);
        else
                fprintf(stdout, "[AFXDP ERROR] flow_monitor %u: record too long\n",
                        nf->chain_position);
        fflush(stdout);
        funlockfile(stdout);
        free(table);
        monitor_tables[nf->nf_id] = NULL;
}

int
afxdp_flow_monitor_register(void *umem_buffer) {
        static bool registered;

        monitor_umem = umem_buffer;
        if (registered)
                return 0;
        if (afxdp_nf_register_type("flow_monitor", afxdp_flow_monitor_handler,
                                   flow_monitor_setup, flow_monitor_teardown) != 0)
                return -1;
        registered = true;
        return 0;
}
