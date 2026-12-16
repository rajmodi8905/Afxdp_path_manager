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
        uint32_t top[8];
        unsigned top_count = 0;

        if (nf->nf_id >= AFXDP_MAX_NFS || !monitor_tables[nf->nf_id])
                return;
        table = monitor_tables[nf->nf_id];
        /* Eight largest flows by packets (simple selection; runs once). */
        for (uint32_t i = 0; i < FM_TABLE_SIZE; i++) {
                unsigned position;

                if (!table->entries[i].used)
                        continue;
                position = top_count < 8 ? top_count++ : 8;
                while (position > 0 && table->entries[top[position - 1]].packets <
                                       table->entries[i].packets) {
                        if (position < 8)
                                top[position] = top[position - 1];
                        position--;
                }
                if (position < 8)
                        top[position] = i;
        }
        printf("{\"native_monitor\":%u,\"nf_id\":%u,\"packets\":%" PRIu64
               ",\"bytes\":%" PRIu64 ",\"ipv4_l4_packets\":%" PRIu64
               ",\"other_packets\":%" PRIu64 ",\"flows\":%" PRIu64
               ",\"table_overflow\":%" PRIu64 ",\"flow_packet_sum\":%" PRIu64
               ",\"top_flows\":[",
               nf->chain_position, nf->nf_id, table->packets, table->bytes,
               table->ipv4_l4_packets, table->other_packets, table->flows,
               table->table_overflow, fm_flow_packet_sum(table));
        for (unsigned i = 0; i < top_count; i++) {
                const struct fm_entry *entry = &table->entries[top[i]];
                const uint8_t *s = (const uint8_t *)&entry->key.src;
                const uint8_t *d = (const uint8_t *)&entry->key.dst;

                printf("%s{\"src\":\"%u.%u.%u.%u\",\"dst\":\"%u.%u.%u.%u\","
                       "\"proto\":%u,\"sport\":%u,\"dport\":%u,"
                       "\"packets\":%" PRIu64 ",\"bytes\":%" PRIu64 "}",
                       i ? "," : "", s[0], s[1], s[2], s[3], d[0], d[1], d[2], d[3],
                       entry->key.proto, ntohs(entry->key.sport),
                       ntohs(entry->key.dport), entry->packets, entry->bytes);
        }
        printf("]}\n");
        fflush(stdout);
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
