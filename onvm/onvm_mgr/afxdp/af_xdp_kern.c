// SPDX-License-Identifier: GPL-2.0-only
/*********************************************************************
 *                     openNetVM
 *              https://sdnfv.github.io
 *
 *   GPL-2.0 LICENSE (required for eBPF programs)
 *
 *   This eBPF program is loaded onto the NIC's XDP hook by the
 *   userspace AF_XDP manager. It acts as the "Gatekeeper":
 *
 *     1. For each incoming packet, check if an AF_XDP socket is
 *        bound to this RX queue in the XSKMAP.
 *     2. If yes  → bpf_redirect_map() into the AF_XDP socket
 *                   (packet goes directly to userspace, bypassing
 *                   the entire Linux kernel network stack).
 *     3. If no   → XDP_PASS (let the kernel handle it normally).
 *
 *   This is the XDP "brain" from the architecture document:
 *     - XDP decides WHICH packets go to the NF manager
 *     - AF_XDP provides the plumbing (UMEM + rings) to deliver them
 *
 *   Compiled with:
 *     clang -O2 -g -target bpf -c af_xdp_kern.c -o af_xdp_kern.o
 *
 *   Reference: xdp-project/xdp-tutorial advanced03-AF_XDP/af_xdp_kern.c
 *
 ********************************************************************/

#include <linux/bpf.h>
#include <bpf/bpf_endian.h>
#include <bpf/bpf_helpers.h>
#include <linux/if_ether.h>
#include <linux/in.h>
#include <linux/ip.h>
#include <linux/tcp.h>
#include <linux/udp.h>

/****************************************************************************
 *
 *  BPF MAPS
 *
 *  These maps live in kernel memory and are shared between:
 *    - This eBPF program (running in kernel context at the NIC driver)
 *    - The userspace AF_XDP manager (reads/writes via file descriptors)
 *
 ****************************************************************************/

/*
 * XSKMAP: Maps RX queue indices → AF_XDP socket file descriptors.
 *
 * When the userspace manager creates an AF_XDP socket and binds it
 * to RX queue N, it inserts the socket fd into xsks_map[N].
 * This eBPF program then uses bpf_redirect_map() to steer packets
 * arriving on queue N directly into that socket.
 *
 * Type:        BPF_MAP_TYPE_XSKMAP
 * Key:         __u32 (RX queue index)
 * Value:       __u32 (XSK socket fd, managed by the kernel)
 * Max entries: 64 (one per possible RX queue)
 */
struct {
        __uint(type, BPF_MAP_TYPE_XSKMAP);
        __type(key, __u32);
        __type(value, __u32);
        __uint(max_entries, 64);
} xsks_map SEC(".maps");

/*
 * Optional pass-through rules for ordinary Linux traffic (experiment E4).
 *
 * The manager fills xpm_pass_ports from AFXDP_XDP_PASS ("tcp:5201,udp:5001")
 * and stores the rule count in xpm_pass_config[0]; see
 * onvm_afxdp_pass_rules.h. A matching IPv4 TCP/UDP frame (source or
 * destination port) goes to the kernel stack. With no rules the count is zero
 * and the program skips the hash lookups, so its behaviour is the historical
 * ARP + SSH policy exactly.
 */
struct xpm_pass_key {
        __u8 proto;     /* IPPROTO_TCP or IPPROTO_UDP           */
        __u8 pad;       /* always zero                          */
        __u16 port;     /* network byte order                   */
};

struct {
        __uint(type, BPF_MAP_TYPE_HASH);
        __type(key, struct xpm_pass_key);
        __type(value, __u8);
        __uint(max_entries, 32);
} xpm_pass_ports SEC(".maps");

struct {
        __uint(type, BPF_MAP_TYPE_ARRAY);
        __type(key, __u32);
        __type(value, __u32);
        __uint(max_entries, 1);
} xpm_pass_config SEC(".maps");

static __always_inline int
xpm_port_passes(__u8 proto, __u16 port)
{
        struct xpm_pass_key key = { .proto = proto, .pad = 0, .port = port };

        return bpf_map_lookup_elem(&xpm_pass_ports, &key) != NULL;
}

static __always_inline int
xpm_pass_rules_active(void)
{
        __u32 zero = 0;
        __u32 *count = bpf_map_lookup_elem(&xpm_pass_config, &zero);

        return count && *count;
}

/****************************************************************************
 *
 *  XDP PROGRAM: Ingress Steering
 *
 *  This is the entry point executed for EVERY packet arriving at the NIC.
 *  It runs in kernel context with near-zero overhead.
 *
 *  Decision logic:
 *    1. Get the RX queue index from the packet context
 *    2. Increment the per-queue packet counter (for monitoring)
 *    3. Check if an AF_XDP socket exists for this queue
 *    4. If yes → redirect into the AF_XDP socket (zero-copy to userspace)
 *    5. If no  → pass to the normal kernel stack
 *
 ****************************************************************************/

SEC("xdp")
int xdp_sock_prog(struct xdp_md *ctx)
{
        void *data_end = (void *)(long)ctx->data_end;
        void *data = (void *)(long)ctx->data;
        struct ethhdr *eth = data;

        /* 1. Boundary check for Ethernet header */
        if ((void *)(eth + 1) > data_end)
                return XDP_PASS;

        /* 2. Pass ARP packets directly to the host network stack 
         *    so the VM can respond to ARP requests. */
        if (eth->h_proto == bpf_htons(ETH_P_ARP))
                return XDP_PASS;

        /* 3. Pass SSH traffic directly to the host network stack 
         *    so your SSH connection is not broken. */
        if (eth->h_proto == bpf_htons(ETH_P_IP)) {
                struct iphdr *iph = (struct iphdr *)(eth + 1);

                /* Boundary check for IP header */
                if ((void *)(iph + 1) > data_end || iph->ihl < 5)
                        return XDP_PASS;

                /* Send all fragments of a datagram to the same reassembly path.
                 * The mask covers the More Fragments bit and the offset. */
                if (iph->frag_off & bpf_htons(0x3fff))
                        return XDP_PASS;

                if (iph->protocol == IPPROTO_TCP) {
                        /* Jump to TCP header (accounting for possible IP options) */
                        struct tcphdr *tcph = (struct tcphdr *)((__u8 *)iph + (iph->ihl * 4));

                        /* Boundary check for TCP header */
                        if ((void *)(tcph + 1) > data_end)
                                return XDP_PASS;

                        /* If destination or source port is 22 (SSH) */
                        if (tcph->dest == bpf_htons(22) || tcph->source == bpf_htons(22))
                                return XDP_PASS;

                        /* Configured pass-through ports (E4, opt-in). */
                        if (xpm_pass_rules_active() &&
                            (xpm_port_passes(IPPROTO_TCP, tcph->dest) ||
                             xpm_port_passes(IPPROTO_TCP, tcph->source)))
                                return XDP_PASS;
                } else if (iph->protocol == IPPROTO_UDP &&
                           xpm_pass_rules_active()) {
                        struct udphdr *udph = (struct udphdr *)((__u8 *)iph + (iph->ihl * 4));

                        if ((void *)(udph + 1) > data_end)
                                return XDP_PASS;
                        if (xpm_port_passes(IPPROTO_UDP, udph->dest) ||
                            xpm_port_passes(IPPROTO_UDP, udph->source))
                                return XDP_PASS;
                }
        }

        /* ----- AF_XDP REDIRECT LOGIC ----- */

        /* Get the RX queue index this packet arrived on */
        int index = ctx->rx_queue_index;

        /* bpf_redirect_map uses the low flag bits as the fallback action when
         * this queue has no XSKMAP entry, avoiding a redundant map lookup. */
        return bpf_redirect_map(&xsks_map, index, XDP_PASS);
}

/* Required license declaration for BPF programs */
/* Redirect-only program (opt-in: manager -P xdp_redirect_prog, harness
 * BENCH_XDP_PROG). Like the DPDK AF_XDP PMD's default program it never reads
 * the packet, so the first touch of the DMA'd frame happens in the user-space
 * RX thread instead of in softirq on the queue's IRQ CPU. P4 measured that
 * touch at ~117 ns per packet when the IRQ CPU is on another NUMA node than
 * the NIC (O2A PDR 2.8 -> 3.66 Mpps at 64 B). It provides no ARP/SSH or
 * AFXDP_XDP_PASS pass-through: use it only where the kernel needs no traffic
 * from the port. */
SEC("xdp")
int xdp_redirect_prog(struct xdp_md *ctx)
{
        return bpf_redirect_map(&xsks_map, ctx->rx_queue_index, XDP_PASS);
}

char _license[] SEC("license") = "GPL";
