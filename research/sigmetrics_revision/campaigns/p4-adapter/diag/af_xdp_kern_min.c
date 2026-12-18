/* P4 diagnosis only: XPM's XDP program reduced to the redirect the DPDK AF_XDP PMD's
 * default program performs. It does not read the packet, so the first touch of the
 * DMA'd frame moves from the IRQ CPU (kernel) to the user-space RX thread.
 * No ARP/SSH pass-through: use on the isolated test ports only. */
#include <linux/bpf.h>
#include <bpf/bpf_helpers.h>

struct {
        __uint(type, BPF_MAP_TYPE_XSKMAP);
        __type(key, __u32);
        __type(value, __u32);
        __uint(max_entries, 64);
} xsks_map SEC(".maps");

SEC("xdp")
int xdp_sock_prog(struct xdp_md *ctx)
{
        return bpf_redirect_map(&xsks_map, ctx->rx_queue_index, XDP_PASS);
}

char _license[] SEC("license") = "GPL";
