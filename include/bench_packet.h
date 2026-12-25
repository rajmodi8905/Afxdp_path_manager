/* SPDX-License-Identifier: BSD-3-Clause */
#ifndef AMMA_BENCH_PACKET_H
#define AMMA_BENCH_PACKET_H

#include <arpa/inet.h>
#include <stdint.h>

#define BENCH_MAGIC UINT32_C(0x414d4d41)
#define BENCH_ETHERTYPE UINT16_C(0x88b5)
#define BENCH_HDR_SIZE 20u

struct bench_hdr {
    uint32_t magic;
    uint32_t seq;
    uint16_t hop_count;
    uint16_t path_id;
    uint64_t tx_timestamp;
} __attribute__((packed));

enum bench_hdr_error {
    BENCH_HDR_OK = 0,
    BENCH_HDR_WRONG_MAGIC = 1u << 0,
    BENCH_HDR_WRONG_PATH = 1u << 1,
    BENCH_HDR_WRONG_HOPS = 1u << 2,
};

static inline uint64_t
bench_bswap64(uint64_t value)
{
    return __builtin_bswap64(value);
}

static inline uint64_t
bench_hton64(uint64_t value)
{
#if __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__
    return bench_bswap64(value);
#else
    return value;
#endif
}

static inline uint64_t
bench_ntoh64(uint64_t value)
{
    return bench_hton64(value);
}

static inline void
bench_hdr_init(struct bench_hdr *header, uint32_t sequence, uint16_t path,
               uint64_t timestamp)
{
    header->magic = htonl(BENCH_MAGIC);
    header->seq = htonl(sequence);
    header->hop_count = htons(0);
    header->path_id = htons(path);
    header->tx_timestamp = bench_hton64(timestamp);
}

static inline int
bench_hdr_increment_hop(struct bench_hdr *header)
{
    uint16_t hops = ntohs(header->hop_count);

    if (hops == UINT16_MAX)
        return -1;
    header->hop_count = htons((uint16_t)(hops + 1));
    return 0;
}

static inline uint32_t
bench_hdr_sequence(const struct bench_hdr *header)
{
    return ntohl(header->seq);
}

static inline uint16_t
bench_hdr_hops(const struct bench_hdr *header)
{
    return ntohs(header->hop_count);
}

static inline uint16_t
bench_hdr_path(const struct bench_hdr *header)
{
    return ntohs(header->path_id);
}

static inline uint64_t
bench_hdr_timestamp(const struct bench_hdr *header)
{
    return bench_ntoh64(header->tx_timestamp);
}

static inline unsigned int
bench_hdr_validate(const struct bench_hdr *header, uint16_t expected_path,
                   uint16_t expected_hops)
{
    unsigned int errors = BENCH_HDR_OK;

    if (ntohl(header->magic) != BENCH_MAGIC)
        errors |= BENCH_HDR_WRONG_MAGIC;
    if (bench_hdr_path(header) != expected_path)
        errors |= BENCH_HDR_WRONG_PATH;
    if (bench_hdr_hops(header) != expected_hops)
        errors |= BENCH_HDR_WRONG_HOPS;
    return errors;
}

_Static_assert(sizeof(struct bench_hdr) == BENCH_HDR_SIZE,
               "benchmark wire header must remain 20 bytes");

#endif
