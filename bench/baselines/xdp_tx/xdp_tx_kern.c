// SPDX-License-Identifier: GPL-2.0
#include <linux/bpf.h>
#include <linux/if_ether.h>
#include <bpf/bpf_helpers.h>

#define BENCH_ETHERTYPE 0x88b5

enum counter_index {
    COUNTER_RX = 0,
    COUNTER_TX_REQUEST = 1,
    COUNTER_ACTION_FAILURE = 2,
    COUNTER_PASS_NON_BENCH = 3,
    COUNTER_COUNT = 4,
};

/* The shared loader expects this compatibility map. XDP_TX never reads it. */
struct {
    __uint(type, BPF_MAP_TYPE_DEVMAP);
    __type(key, __u32);
    __type(value, __u32);
    __uint(max_entries, 1);
} tx_port SEC(".maps");

struct {
    __uint(type, BPF_MAP_TYPE_PERCPU_ARRAY);
    __type(key, __u32);
    __type(value, __u64);
    __uint(max_entries, COUNTER_COUNT);
} counters SEC(".maps");

static __always_inline void
count(__u32 index)
{
    __u64 *value = bpf_map_lookup_elem(&counters, &index);

    if (value)
        (*value)++;
}

SEC("xdp")
int xdp_tx_same(struct xdp_md *ctx)
{
    void *data = (void *)(long)ctx->data;
    void *data_end = (void *)(long)ctx->data_end;
    struct ethhdr *eth = data;
    __u8 temporary[ETH_ALEN];

    if ((void *)(eth + 1) > data_end)
        return XDP_DROP;
    if (eth->h_proto != __builtin_bswap16(BENCH_ETHERTYPE)) {
        count(COUNTER_PASS_NON_BENCH);
        return XDP_PASS;
    }

    count(COUNTER_RX);
    __builtin_memcpy(temporary, eth->h_source, ETH_ALEN);
    __builtin_memcpy(eth->h_source, eth->h_dest, ETH_ALEN);
    __builtin_memcpy(eth->h_dest, temporary, ETH_ALEN);
    count(COUNTER_TX_REQUEST);
    return XDP_TX;
}

char LICENSE[] SEC("license") = "GPL";
