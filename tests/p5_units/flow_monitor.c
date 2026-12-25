/* SPDX-License-Identifier: BSD-3-Clause */
/* Unit tests for the native flow_monitor accounting table (no DPDK, no NIC). */
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>

#include "nfs/afxdp_flow_monitor_table.h"

static uint32_t
frame(uint8_t *out, uint8_t proto, uint32_t src, uint16_t sport, uint16_t dport,
      uint32_t length) {
        memset(out, 0, length);
        out[12] = 0x08; out[13] = 0x00;
        out[14] = 0x45; out[14 + 9] = proto;
        out[14 + 12] = 198; out[14 + 13] = 18; out[14 + 14] = (uint8_t)(src >> 8);
        out[14 + 15] = (uint8_t)src;
        out[14 + 19] = 1;
        out[34] = (uint8_t)(sport >> 8); out[35] = (uint8_t)sport;
        out[36] = (uint8_t)(dport >> 8); out[37] = (uint8_t)dport;
        return length;
}

int
main(void) {
        struct fm_table *table = calloc(1, sizeof(*table));
        uint8_t buffer[1514];
        struct fm_key key;

        assert(table);
        /* Non-IPv4 (benchmark EtherType) and truncated frames are only counted. */
        memset(buffer, 0, sizeof(buffer));
        buffer[12] = 0x88; buffer[13] = 0xb5;
        fm_account(table, buffer, 60);
        assert(!fm_parse(buffer, 60, &key));
        frame(buffer, 17, 1, 1000, 2000, 60);
        assert(!fm_parse(buffer, 37, &key));
        fm_account(table, buffer, 37);
        /* IPv6 / IHL < 5 / ICMP are not keyed. */
        frame(buffer, 17, 1, 1000, 2000, 60); buffer[14] = 0x65;
        assert(!fm_parse(buffer, 60, &key));
        frame(buffer, 17, 1, 1000, 2000, 60); buffer[14] = 0x44;
        assert(!fm_parse(buffer, 60, &key));
        frame(buffer, 1, 1, 1000, 2000, 60);
        assert(!fm_parse(buffer, 60, &key));
        assert(table->packets == 2 && table->other_packets == 2 && table->flows == 0);

        /* 56 UDP flows x 100 frames + one TCP flow. */
        for (uint32_t round = 0; round < 100; round++)
                for (uint32_t f = 0; f < 56; f++) {
                        frame(buffer, 17, f + 1, 40000, 0x8000 | round, 1514);
                        /* Distinct dport per round would make new flows; key on a
                         * fixed dport instead so each source is one flow. */
                        buffer[36] = 0x80; buffer[37] = 0x00;
                        fm_account(table, buffer, 1514);
                }
        frame(buffer, 6, 9, 5201, 40001, 66);
        fm_account(table, buffer, 66);
        assert(table->flows == 57);
        assert(table->ipv4_l4_packets == 5601);
        assert(table->packets == 5603);
        assert(fm_flow_packet_sum(table) == table->ipv4_l4_packets);
        assert(table->table_overflow == 0);
        assert(table->bytes == 60 + 37 + 5600u * 1514u + 66);

        /* Saturation: more distinct flows than slots overflow without eviction,
         * and totals stay exact. */
        struct fm_table *full = calloc(1, sizeof(*full));
        assert(full);
        uint64_t sent = 0;
        for (uint32_t f = 0; f < FM_TABLE_SIZE + 500; f++) {
                frame(buffer, 17, f, (uint16_t)f, (uint16_t)(f * 7), 64);
                fm_account(full, buffer, 64);
                sent++;
        }
        assert(full->packets == sent && full->ipv4_l4_packets == sent);
        assert(full->flows <= FM_TABLE_SIZE);
        assert(fm_flow_packet_sum(full) + full->table_overflow == sent);
        assert(full->table_overflow >= 500);
        free(full);

        /* Teardown record: one complete newline-terminated line per stage (the
         * NF threads emit them concurrently, so it must be a single write). */
        char record[FM_RECORD_MAX];
        size_t length = fm_format_record(table, 1, 7, record, sizeof(record));
        assert(length > 0 && length == strlen(record));
        assert(record[length - 1] == '\n' && strchr(record, '\n') == record + length - 1);
        const char prefix[] = "{\"native_monitor\":1,\"nf_id\":7,\"packets\":5603,";
        assert(strncmp(record, prefix, sizeof(prefix) - 1) == 0);
        assert(strstr(record, "\"ipv4_l4_packets\":5601,") && strstr(record, "\"flow_packet_sum\":5601,"));
        assert(strstr(record, "\"sport\":40000,\"dport\":32768,\"packets\":100,"));
        assert(strcmp(record + length - 4, "}]}\n") == 0);
        /* Too small: nothing rather than a truncated record. */
        assert(fm_format_record(table, 1, 7, record, 64) == 0);
        assert(fm_format_record(table, 1, 7, record, length) == 0);
        assert(fm_format_record(table, 1, 7, record, length + 1) == length);
        /* Worst case (8 maximal flows, 20-digit counters) fits FM_RECORD_MAX. */
        struct fm_table *big = calloc(1, sizeof(*big));
        assert(big);
        for (uint32_t i = 0; i < FM_TOP_FLOWS + 1; i++) {
                big->entries[i].used = true;
                memset(&big->entries[i].key, 0xff, sizeof(big->entries[i].key));
                big->entries[i].packets = big->entries[i].bytes = UINT64_MAX;
        }
        big->packets = big->bytes = big->ipv4_l4_packets = big->other_packets = UINT64_MAX;
        big->flows = big->table_overflow = UINT64_MAX;
        assert(fm_format_record(big, ~0u, ~0u, record, sizeof(record)) > 0);
        free(big);
        /* Print one record per stage for bench/tests/test_p5_harness.py. */
        if (getenv("FM_PRINT_RECORDS"))
                for (unsigned stage = 0; stage < 2; stage++) {
                        length = fm_format_record(table, stage, stage, record, sizeof(record));
                        fwrite(record, 1, length, stdout);
                }
        free(table);
        puts("flow_monitor table tests: PASS");
        return 0;
}
