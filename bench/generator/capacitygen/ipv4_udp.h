/* SPDX-License-Identifier: BSD-3-Clause */
/*
 * IPv4/UDP traffic mode of capacitygen (P5 experiment E5 at throughput).
 *
 * The upstream payload_scan and aes_encrypt NFs act only on IPv4 UDP/TCP and
 * rewrite the whole UDP payload, so frame identity lives in headers neither
 * touches, as in bench/manager/combined/e5_check.py:
 *   flow      Ethernet destination/source flow MAC (unchanged steering) and
 *             IPv4 source 198.18.0.(flow + 1)
 *   run       UDP source port = 16-bit run nonce (1024..65535)
 *   sequence  31 bits: UDP destination port low 15 bits (bit 15 set) and the
 *             IPv4 identification field
 *   phase     IPv4 TOS = phase << 2 (0 warmup, 1 measured)
 * The destination 0.0.0.1 is a martian the Linux stack drops on input.
 *
 * Header-only and libc-only so tests/p5_units can check it without DPDK.
 */
#ifndef CAPACITYGEN_IPV4_UDP_H
#define CAPACITYGEN_IPV4_UDP_H

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#define E5_ETHERTYPE_IPV4 0x0800u
#define E5_ETH_LEN 14u
#define E5_IPV4_LEN 20u
#define E5_UDP_LEN 8u
#define E5_L4_PAYLOAD_OFFSET (E5_ETH_LEN + E5_IPV4_LEN + E5_UDP_LEN)
#define E5_MAX_SEQUENCE (UINT64_C(1) << 31)

static inline uint16_t
e5_load16(const uint8_t *p) { return (uint16_t)((p[0] << 8) | p[1]); }

static inline void
e5_store16(uint8_t *p, uint16_t v) { p[0] = (uint8_t)(v >> 8); p[1] = (uint8_t)v; }

static inline uint16_t
e5_ipv4_checksum(const uint8_t *header) {
        uint32_t sum = 0;

        for (unsigned i = 0; i < E5_IPV4_LEN; i += 2)
                sum += e5_load16(header + i);
        while (sum >> 16)
                sum = (sum & 0xffffu) + (sum >> 16);
        return (uint16_t)~sum;
}

/* Payload bytes of a frame_size (FCS included) frame; 0 if it cannot fit. */
static inline unsigned
e5_payload_length(unsigned frame_size) {
        return frame_size >= 64 && frame_size - 4 > E5_L4_PAYLOAD_OFFSET
                ? frame_size - 4 - E5_L4_PAYLOAD_OFFSET : 0;
}

static inline uint16_t
e5_run_nonce(uint64_t run_id) { return (uint16_t)(1024u + run_id % 64512u); }

/*
 * Write the IPv4 and UDP headers at frame + 14 (the caller fills Ethernet
 * addresses and the payload). Returns false for a sequence beyond 31 bits.
 */
static inline bool
e5_write_headers(uint8_t *frame, unsigned frame_size, unsigned flow,
                 uint64_t sequence, unsigned phase, uint16_t nonce) {
        uint8_t *ip = frame + E5_ETH_LEN, *udp = ip + E5_IPV4_LEN;
        unsigned payload = e5_payload_length(frame_size);

        if (sequence >= E5_MAX_SEQUENCE || !payload || flow > 253 || phase > 1)
                return false;
        e5_store16(frame + 12, E5_ETHERTYPE_IPV4);
        memset(ip, 0, E5_IPV4_LEN);
        ip[0] = 0x45;
        ip[1] = (uint8_t)(phase << 2);
        e5_store16(ip + 2, (uint16_t)(E5_IPV4_LEN + E5_UDP_LEN + payload));
        e5_store16(ip + 4, (uint16_t)(sequence & 0xffffu));
        e5_store16(ip + 6, 0x4000);
        ip[8] = 64;
        ip[9] = 17;
        ip[12] = 198; ip[13] = 18; ip[14] = 0; ip[15] = (uint8_t)(flow + 1);
        ip[16] = 0; ip[17] = 0; ip[18] = 0; ip[19] = 1;
        e5_store16(ip + 10, e5_ipv4_checksum(ip));
        e5_store16(udp, nonce);
        e5_store16(udp + 2, (uint16_t)(0x8000u | ((sequence >> 16) & 0x7fffu)));
        e5_store16(udp + 4, (uint16_t)(E5_UDP_LEN + payload));
        e5_store16(udp + 6, 0);
        return true;
}

enum e5_parse_result { E5_AMBIENT = 0, E5_MALFORMED = 1, E5_OK = 2 };

/*
 * Classify a received frame of length bytes (no FCS). E5_AMBIENT: not this
 * run's traffic. E5_MALFORMED: this run's frame with an inconsistent header.
 * E5_OK: *sequence and *phase filled; the caller checks the flow MAC and the
 * payload. expected_flow is the flow derived from the destination MAC.
 */
static inline enum e5_parse_result
e5_parse(const uint8_t *frame, unsigned length, unsigned frame_size,
         uint16_t nonce, unsigned expected_flow, uint64_t *sequence,
         unsigned *phase) {
        const uint8_t *ip = frame + E5_ETH_LEN, *udp = ip + E5_IPV4_LEN;
        uint16_t dport;

        if (length < E5_L4_PAYLOAD_OFFSET || e5_load16(frame + 12) != E5_ETHERTYPE_IPV4 ||
            ip[0] != 0x45 || ip[9] != 17 || ip[16] || ip[17] || ip[18] || ip[19] != 1 ||
            e5_load16(udp) != nonce)
                return E5_AMBIENT;
        dport = e5_load16(udp + 2);
        if (!(dport & 0x8000u))
                return E5_AMBIENT;
        if (length != frame_size - 4 || (ip[1] >> 2) > 1 || (ip[1] & 3) ||
            ip[12] != 198 || ip[13] != 18 || ip[14] || ip[15] != expected_flow + 1 ||
            e5_load16(ip + 2) != length - E5_ETH_LEN ||
            e5_load16(udp + 4) != length - E5_ETH_LEN - E5_IPV4_LEN ||
            e5_ipv4_checksum(ip) != 0)
                return E5_MALFORMED;
        *sequence = ((uint64_t)(dport & 0x7fffu) << 16) | e5_load16(ip + 4);
        *phase = ip[1] >> 2;
        return E5_OK;
}

#endif /* CAPACITYGEN_IPV4_UDP_H */
