// SPDX-License-Identifier: GPL-2.0
#include <linux/bpf.h>
#include <linux/if_ether.h>
#include <bpf/bpf_endian.h>
#include <bpf/bpf_helpers.h>

#define BENCH_ETHERTYPE 0x88b5
#define BENCH_MAGIC 0x414d4d41
#define KNI_RECIRC_PATH 10
#define KNI_FINAL_PATH 11

struct bench_hdr {
    __u32 magic;
    __u32 sequence;
    __u16 hop_count;
    __u16 path_id;
    __u64 timestamp;
} __attribute__((packed));

enum counter_index {
    COUNTER_BENCHMARK_RX = 0,
    COUNTER_RECIRC_TRANSITIONS = 1,
    COUNTER_FINAL_PACKETS = 2,
    COUNTER_INVALID_STATE = 3,
    COUNTER_NON_BENCHMARK = 4,
    COUNTER_COUNT = 5,
};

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
int kni_recirculation_reflector(struct xdp_md *ctx)
{
    void *data = (void *)(long)ctx->data;
    void *data_end = (void *)(long)ctx->data_end;
    struct ethhdr *ethernet = data;
    struct bench_hdr *header;
    __u8 temporary[ETH_ALEN];
    __u16 path;
    __u16 hops;

    if ((void *)(ethernet + 1) > data_end)
        return XDP_DROP;
    if (ethernet->h_proto != bpf_htons(BENCH_ETHERTYPE)) {
        count(COUNTER_NON_BENCHMARK);
        return XDP_PASS;
    }
    header = (struct bench_hdr *)(ethernet + 1);
    if ((void *)(header + 1) > data_end) {
        count(COUNTER_INVALID_STATE);
        return XDP_DROP;
    }
    count(COUNTER_BENCHMARK_RX);
    if (header->magic != bpf_htonl(BENCH_MAGIC)) {
        count(COUNTER_INVALID_STATE);
        return XDP_DROP;
    }
    path = bpf_ntohs(header->path_id);
    hops = bpf_ntohs(header->hop_count);
    if (path == KNI_RECIRC_PATH && hops == 2) {
        header->path_id = bpf_htons(KNI_FINAL_PATH);
        __builtin_memcpy(temporary, ethernet->h_source, ETH_ALEN);
        __builtin_memcpy(ethernet->h_source, ethernet->h_dest, ETH_ALEN);
        __builtin_memcpy(ethernet->h_dest, temporary, ETH_ALEN);
        count(COUNTER_RECIRC_TRANSITIONS);
        return XDP_TX;
    }
    if (path == KNI_FINAL_PATH && hops == 4) {
        count(COUNTER_FINAL_PACKETS);
        return XDP_PASS;
    }
    count(COUNTER_INVALID_STATE);
    return XDP_DROP;
}

char LICENSE[] SEC("license") = "GPL";
