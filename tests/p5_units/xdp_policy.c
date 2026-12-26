/* SPDX-License-Identifier: BSD-3-Clause */
/*
 * Decision-logic test of onvm/onvm_mgr/afxdp/af_xdp_kern.c compiled as plain
 * C against a mock bpf_helpers.h. It does not exercise the kernel verifier;
 * the manager's program load is the verifier check (see the P5 plan).
 */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <arpa/inet.h>

#include "../../onvm/onvm_mgr/afxdp/af_xdp_kern.c"

static int socket_bound = 1;
static struct { unsigned char proto; unsigned short port; } rules[8];
static unsigned rule_count;
static unsigned config_value;
static unsigned lookups;

static void *
bpf_map_lookup_elem(void *map, const void *key) {
        static unsigned char present = 1;
        lookups++;
        if (map == (void *)&xpm_pass_config)
                return &config_value;
        if (map == (void *)&xpm_pass_ports) {
                const struct xpm_pass_key *k = key;
                assert(k->pad == 0);
                for (unsigned i = 0; i < rule_count; i++)
                        if (rules[i].proto == k->proto && htons(rules[i].port) == k->port)
                                return &present;
                return NULL;
        }
        assert(!"unexpected map");
        return NULL;
}

static long
bpf_redirect_map(void *map, unsigned long long key, unsigned long long flags) {
        assert(map == (void *)&xsks_map);
        (void)key;
        return socket_bound ? XDP_REDIRECT : (long)flags;
}

static unsigned char packet[256];

/* xdp_md carries 32-bit offsets that the program casts to pointers, so the
 * test is linked -no-pie to keep this static buffer below 4 GiB. */
static int
decide(unsigned length) {
        struct xdp_md md;
        unsigned long base = (unsigned long)packet;
        if (base + length > 0xffffffffUL)
                return -2;
        memset(&md, 0, sizeof(md));
        md.data = (unsigned)base;
        md.data_end = (unsigned)(base + length);
        return xdp_sock_prog(&md);
}

static unsigned
ipv4(unsigned char proto, unsigned short sport, unsigned short dport) {
        memset(packet, 0, sizeof(packet));
        packet[12] = 0x08; packet[13] = 0x00;
        packet[14] = 0x45; packet[14 + 9] = proto;
        packet[34] = sport >> 8; packet[35] = sport & 0xff;
        packet[36] = dport >> 8; packet[37] = dport & 0xff;
        return 64;
}

int
main(void) {
        if (decide(0) == -2) {
                puts("xdp policy test: SKIP (static buffer above 4 GiB)");
                return 0;
        }
        /* Historical policy with no rules. */
        memset(packet, 0, sizeof(packet)); packet[12] = 0x08; packet[13] = 0x06;
        assert(decide(60) == XDP_PASS);                       /* ARP */
        memset(packet, 0, sizeof(packet)); packet[12] = 0x88; packet[13] = 0xb5;
        assert(decide(60) == XDP_REDIRECT);                   /* benchmark */
        assert(decide(10) == XDP_PASS);                       /* truncated */
        assert(decide(ipv4(6, 40000, 22)) == XDP_PASS);       /* SSH */
        assert(decide(ipv4(6, 22, 40000)) == XDP_PASS);
        lookups = 0;
        assert(decide(ipv4(6, 40000, 5201)) == XDP_REDIRECT); /* TCP, no rule */
        assert(decide(ipv4(17, 40000, 5201)) == XDP_REDIRECT);/* UDP, no rule */
        assert(lookups == 2);  /* only the rule-count check, no hash lookups */
        socket_bound = 0;
        assert(decide(ipv4(6, 40000, 5201)) == XDP_PASS);     /* no XSK on queue */
        socket_bound = 1;

        /* Rules tcp:5201 and udp:5001. */
        rules[0].proto = 6; rules[0].port = 5201;
        rules[1].proto = 17; rules[1].port = 5001;
        rule_count = 2; config_value = 2;
        assert(decide(ipv4(6, 40000, 5201)) == XDP_PASS);
        assert(decide(ipv4(6, 5201, 40000)) == XDP_PASS);
        assert(decide(ipv4(6, 40000, 5001)) == XDP_REDIRECT); /* proto matters */
        assert(decide(ipv4(17, 40000, 5001)) == XDP_PASS);
        assert(decide(ipv4(17, 5001, 40000)) == XDP_PASS);
        assert(decide(ipv4(17, 40000, 5201)) == XDP_REDIRECT);
        assert(decide(ipv4(1, 0, 0)) == XDP_REDIRECT);         /* ICMP */
        /* E5 traffic (UDP to 0x8000|seq) still reaches XPM. */
        assert(decide(ipv4(17, 4242, 0x8001)) == XDP_REDIRECT);
        /* Truncated UDP header passes only while rules are active. */
        ipv4(17, 40000, 5001);
        assert(decide(14 + 20 + 4) == XDP_PASS);
        config_value = 0;
        assert(decide(14 + 20 + 4) == XDP_REDIRECT);
        /* IP options shift the L4 header. */
        config_value = 2;
        memset(packet, 0, sizeof(packet));
        packet[12] = 0x08; packet[14] = 0x46; packet[14 + 9] = 6;
        packet[38] = 5201 >> 8; packet[39] = 5201 & 0xff;     /* sport at +24 */
        packet[40] = 0x9c; packet[41] = 0x40;
        assert(decide(80) == XDP_PASS);
        puts("XDP pass policy decision tests: PASS");
        return 0;
}
