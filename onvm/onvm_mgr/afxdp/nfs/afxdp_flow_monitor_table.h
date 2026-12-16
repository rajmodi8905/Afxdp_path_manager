/*
 * Per-flow traffic accounting for the native flow_monitor NF (experiment E5).
 *
 * Header-only and libc-only so tests/p5_units can check it without DPDK or a
 * NIC. A table belongs to exactly one native NF thread; nothing here locks.
 * IPv4 TCP/UDP frames are keyed by their 5-tuple; every other frame is only
 * counted. A full probe window counts the frame in table_overflow instead of
 * evicting a flow, so totals stay exact even when the flow table is full.
 */
#ifndef _AFXDP_FLOW_MONITOR_TABLE_H_
#define _AFXDP_FLOW_MONITOR_TABLE_H_

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#define FM_TABLE_SIZE 4096u      /* power of two */
#define FM_MAX_PROBE 16u

struct fm_key {
        uint32_t src;            /* network byte order */
        uint32_t dst;            /* network byte order */
        uint16_t sport;          /* network byte order */
        uint16_t dport;          /* network byte order */
        uint8_t proto;
        uint8_t pad[3];
};

struct fm_entry {
        struct fm_key key;
        uint64_t packets;
        uint64_t bytes;
        bool used;
};

struct fm_table {
        struct fm_entry entries[FM_TABLE_SIZE];
        uint64_t packets;        /* every frame seen               */
        uint64_t bytes;
        uint64_t ipv4_l4_packets; /* IPv4 TCP/UDP frames            */
        uint64_t other_packets;  /* everything else                */
        uint64_t table_overflow; /* keyed frames with no free slot */
        uint64_t flows;          /* occupied entries               */
};

/* 1 and *key filled for an IPv4 TCP/UDP frame with complete headers. */
static inline int
fm_parse(const uint8_t *frame, uint32_t length, struct fm_key *key) {
        uint32_t ihl;
        uint8_t proto;

        if (!frame || length < 14u + 20u || frame[12] != 0x08 || frame[13] != 0x00)
                return 0;
        if ((frame[14] >> 4) != 4)
                return 0;
        ihl = (uint32_t)(frame[14] & 0x0f) * 4u;
        if (ihl < 20u || length < 14u + ihl + 4u)
                return 0;
        proto = frame[14 + 9];
        if (proto != 6 && proto != 17)
                return 0;
        memset(key, 0, sizeof(*key));
        memcpy(&key->src, frame + 14 + 12, 4);
        memcpy(&key->dst, frame + 14 + 16, 4);
        memcpy(&key->sport, frame + 14 + ihl, 2);
        memcpy(&key->dport, frame + 14 + ihl + 2, 2);
        key->proto = proto;
        return 1;
}

static inline uint32_t
fm_hash(const struct fm_key *key) {
        uint64_t h = 0x9e3779b97f4a7c15ull;

        h ^= key->src;
        h *= 0xff51afd7ed558ccdull;
        h ^= key->dst;
        h *= 0xc4ceb9fe1a85ec53ull;
        h ^= ((uint64_t)key->sport << 24) ^ ((uint64_t)key->dport << 8) ^ key->proto;
        h ^= h >> 33;
        h *= 0xff51afd7ed558ccdull;
        h ^= h >> 29;
        return (uint32_t)h;
}

static inline void
fm_account(struct fm_table *table, const uint8_t *frame, uint32_t length) {
        struct fm_key key;
        uint32_t slot;

        table->packets++;
        table->bytes += length;
        if (!fm_parse(frame, length, &key)) {
                table->other_packets++;
                return;
        }
        table->ipv4_l4_packets++;
        slot = fm_hash(&key) & (FM_TABLE_SIZE - 1u);
        for (uint32_t probe = 0; probe < FM_MAX_PROBE; probe++) {
                struct fm_entry *entry =
                        &table->entries[(slot + probe) & (FM_TABLE_SIZE - 1u)];

                if (!entry->used) {
                        entry->used = true;
                        entry->key = key;
                        table->flows++;
                }
                if (memcmp(&entry->key, &key, sizeof(key)) == 0) {
                        entry->packets++;
                        entry->bytes += length;
                        return;
                }
        }
        table->table_overflow++;
}

/* Sum over flow entries; with no overflow it equals ipv4_l4_packets. */
static inline uint64_t
fm_flow_packet_sum(const struct fm_table *table) {
        uint64_t sum = 0;

        for (uint32_t i = 0; i < FM_TABLE_SIZE; i++)
                if (table->entries[i].used)
                        sum += table->entries[i].packets;
        return sum;
}

#endif /* _AFXDP_FLOW_MONITOR_TABLE_H_ */
