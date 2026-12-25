/* SPDX-License-Identifier: BSD-3-Clause */
/* Unit tests for capacitygen's IPv4/UDP (E5) frame identity (no DPDK). */
#include <assert.h>
#include <stdio.h>

#include "ipv4_udp.h"

int
main(void) {
        uint8_t frame[1518];
        uint64_t sequence;
        unsigned phase;
        const uint16_t nonce = e5_run_nonce(0x123456789ull);

        assert(nonce >= 1024);
        assert(e5_payload_length(64) == 60 - 42);
        assert(e5_payload_length(1518) == 1514 - 42);
        assert(e5_payload_length(46) == 0);

        static const uint64_t sequences[] = { 0, 1, 0xffff, 0x10000, 0x12345678, (1ull << 31) - 1 };
        static const unsigned sizes[] = { 64, 128, 1024, 1518 };
        for (unsigned z = 0; z < 4; z++)
                for (unsigned i = 0; i < sizeof(sequences) / sizeof(sequences[0]); i++)
                        for (unsigned p = 0; p < 2; p++) {
                                unsigned size = sizes[z];
                                memset(frame, 0xaa, sizeof(frame));
                                assert(e5_write_headers(frame, size, 7, sequences[i], p, nonce));
                                assert(e5_ipv4_checksum(frame + 14) == 0);
                                assert(e5_parse(frame, size - 4, size, nonce, 7, &sequence, &phase) == E5_OK);
                                assert(sequence == sequences[i] && phase == p);
                                /* Another run, another flow MAC, wrong length. */
                                assert(e5_parse(frame, size - 4, size, (uint16_t)(nonce + 1), 7,
                                                &sequence, &phase) == E5_AMBIENT);
                                assert(e5_parse(frame, size - 4, size, nonce, 8, &sequence, &phase) == E5_MALFORMED);
                                assert(e5_parse(frame, size - 5, size, nonce, 7, &sequence, &phase) == E5_MALFORMED);
                        }
        assert(!e5_write_headers(frame, 64, 0, 1ull << 31, 0, nonce));
        assert(!e5_write_headers(frame, 64, 0, 0, 2, nonce));
        /* A corrupted header (checksum) is malformed; the payload is not part
         * of the identity, so a rewritten payload still parses. */
        assert(e5_write_headers(frame, 128, 3, 99, 1, nonce));
        memset(frame + E5_L4_PAYLOAD_OFFSET, 0x5c, 128 - 4 - E5_L4_PAYLOAD_OFFSET);
        assert(e5_parse(frame, 124, 128, nonce, 3, &sequence, &phase) == E5_OK);
        frame[14 + 8] = 63;   /* TTL changed without checksum update */
        assert(e5_parse(frame, 124, 128, nonce, 3, &sequence, &phase) == E5_MALFORMED);
        /* Benchmark EtherType is ambient in this mode. */
        frame[12] = 0x88; frame[13] = 0xb5;
        assert(e5_parse(frame, 124, 128, nonce, 3, &sequence, &phase) == E5_AMBIENT);
        puts("capacitygen IPv4/UDP identity tests: PASS");
        return 0;
}
