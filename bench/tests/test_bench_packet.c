/* SPDX-License-Identifier: BSD-3-Clause */
#include <assert.h>
#include <stdint.h>
#include <string.h>

#include "../common/bench_packet.h"

int
main(void)
{
    static const uint8_t expected[BENCH_HDR_SIZE] = {
        0x41, 0x4d, 0x4d, 0x41, 0x01, 0x02, 0x03, 0x04,
        0x00, 0x00, 0x12, 0x34, 0x01, 0x02, 0x03, 0x04,
        0x05, 0x06, 0x07, 0x08,
    };
    struct bench_hdr header;

    bench_hdr_init(&header, UINT32_C(0x01020304), UINT16_C(0x1234),
                   UINT64_C(0x0102030405060708));
    assert(memcmp(&header, expected, sizeof(expected)) == 0);
    assert(bench_hdr_sequence(&header) == UINT32_C(0x01020304));
    assert(bench_hdr_path(&header) == UINT16_C(0x1234));
    assert(bench_hdr_timestamp(&header) == UINT64_C(0x0102030405060708));
    assert(bench_hdr_validate(&header, UINT16_C(0x1234), 0) == BENCH_HDR_OK);

    for (unsigned int hop = 1; hop <= 4; hop++) {
        assert(bench_hdr_increment_hop(&header) == 0);
        assert(bench_hdr_hops(&header) == hop);
    }
    assert(bench_hdr_validate(&header, UINT16_C(0x1234), 4) == BENCH_HDR_OK);
    assert(bench_hdr_validate(&header, UINT16_C(0x4321), 4) &
           BENCH_HDR_WRONG_PATH);
    assert(bench_hdr_validate(&header, UINT16_C(0x1234), 3) &
           BENCH_HDR_WRONG_HOPS);

    header.hop_count = htons(UINT16_MAX);
    assert(bench_hdr_increment_hop(&header) == -1);
    assert(bench_hdr_hops(&header) == UINT16_MAX);
    return 0;
}
