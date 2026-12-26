/* SPDX-License-Identifier: BSD-3-Clause
 * Benchmark NF kept outside the pristine OpenNetVM checkout. */
#include <getopt.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <rte_ether.h>
#include <rte_mbuf.h>

#include "onvm_nflib.h"
#include "onvm_bench_packet.h"

#define NF_TAG "amma_l2fwd"

enum forward_mode {
        FORWARD_UNSET = 0,
        FORWARD_TO_NF,
        FORWARD_OUT,
};

static enum forward_mode mode;
static uint32_t destination;
static uint64_t packets;
static uint64_t benchmark_packets;
static uint64_t hop_failures;

static int
parse_app_args(int argc, char **argv) {
        static const struct option options[] = {
            {"next-service", required_argument, NULL, 'n'},
            {"out-port", required_argument, NULL, 'o'},
            {NULL, 0, NULL, 0},
        };
        int option;

        optind = 1;
        while ((option = getopt_long(argc, argv, "n:o:", options, NULL)) != -1) {
                if (option == 'n' && mode == FORWARD_UNSET) {
                        mode = FORWARD_TO_NF;
                        destination = strtoul(optarg, NULL, 10);
                } else if (option == 'o' && mode == FORWARD_UNSET) {
                        mode = FORWARD_OUT;
                        destination = strtoul(optarg, NULL, 10);
                } else {
                        return -1;
                }
        }
        return mode == FORWARD_UNSET ? -1 : 0;
}

static int
is_benchmark_packet(struct rte_mbuf *pkt) {
        uint8_t *data;
        uint16_t ether_type;

        if (pkt->pkt_len < 14u + BENCH_HDR_SIZE || pkt->data_len < 14u + BENCH_HDR_SIZE)
                return 0;
        data = rte_pktmbuf_mtod(pkt, uint8_t *);
        memcpy(&ether_type, data + 12, sizeof(ether_type));
        return ntohs(ether_type) == BENCH_ETHERTYPE;
}

static int
packet_handler(struct rte_mbuf *pkt, struct onvm_pkt_meta *meta,
               __attribute__((unused)) struct onvm_nf_local_ctx *ctx) {
        packets++;
        if (is_benchmark_packet(pkt)) {
                benchmark_packets++;
                if (onvm_bench_increment_hop(pkt) != 0) {
                        hop_failures++;
                        meta->action = ONVM_NF_ACTION_DROP;
                        return 0;
                }
        }

        if (mode == FORWARD_TO_NF) {
                meta->action = ONVM_NF_ACTION_TONF;
                meta->destination = destination;
        } else {
                struct rte_ether_hdr *ether = rte_pktmbuf_mtod(pkt, struct rte_ether_hdr *);
                struct rte_ether_addr temporary = ether->d_addr;
                ether->d_addr = ether->s_addr;
                ether->s_addr = temporary;
                meta->action = ONVM_NF_ACTION_OUT;
                meta->destination = destination;
        }
        return 0;
}

int
main(int argc, char **argv) {
        struct onvm_nf_local_ctx *ctx = onvm_nflib_init_nf_local_ctx();
        struct onvm_nf_function_table *functions = onvm_nflib_init_nf_function_table();
        int offset;

        onvm_nflib_start_signal_handler(ctx, NULL);
        functions->pkt_handler = packet_handler;
        offset = onvm_nflib_init(argc, argv, NF_TAG, ctx, functions);
        if (offset < 0) {
                onvm_nflib_stop(ctx);
                return offset == ONVM_SIGNAL_TERMINATION ? 0 : 1;
        }
        argc -= offset;
        argv += offset;
        if (parse_app_args(argc, argv) != 0) {
                fprintf(stderr, "exactly one of --next-service or --out-port is required\n");
                onvm_nflib_stop(ctx);
                return 64;
        }

        onvm_nflib_run(ctx);
        onvm_nflib_stop(ctx);
        printf("AMMA_NF_FINAL mode=%s destination=%" PRIu32
               " packets=%" PRIu64 " benchmark_packets=%" PRIu64
               " hop_failures=%" PRIu64 "\n",
               mode == FORWARD_TO_NF ? "next" : "out", destination,
               packets, benchmark_packets, hop_failures);
        return hop_failures == 0 ? 0 : 1;
}
