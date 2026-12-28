/* SPDX-License-Identifier: BSD-3-Clause
 *
 * P4 competitor host: a stock OpenNetVM NF (pristine nflib 61ce33a) that runs
 * XPM's native processing functions in-process on the mbuf it owns, with no
 * copy, then forwards the same mbuf to the next service or out of a port.
 *
 *   onvm_native_adapter_nf <EAL> -- -r SERVICE -n INSTANCE -- \
 *       --native TYPE[,TYPE...] [--onvm-hop] \
 *       (--next-service N | --out-port P) [--pool-sample-ms MS] \
 *       [--first-position N]
 *
 * --onvm-hop first runs the stock benchmark NF's own ONVM hop (fused
 * variant: native stages fused into the preceding ONVM NF).
 * --first-position numbers the first native stage in the whole chain, so that
 * the flow_monitor records of separate processes stay distinguishable.
 * --pool-sample-ms samples packet-pool occupancy from the NF's idle loop
 * callback (ONVM user_actions) and prints a summary at exit.
 */
#include <getopt.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <rte_cycles.h>
#include <rte_mbuf.h>
#include <rte_mempool.h>

#include "onvm_nflib.h"

#include "adapter_host.h"

#define NF_TAG "xpm_adapter"
#define POOL_BUCKETS 64

static struct adapter_host host;
static char native_spec[512];
static unsigned first_position;

static struct {
        uint64_t interval_cycles;
        uint64_t next;
        uint64_t samples;
        uint64_t in_use_min;
        uint64_t in_use_max;
        uint64_t in_use_sum;
        uint64_t histogram[POOL_BUCKETS];
        unsigned size;
} pool_sampler;

static int
parse_app_args(int argc, char **argv) {
        static const struct option options[] = {
            {"native", required_argument, NULL, 'a'},
            {"onvm-hop", no_argument, NULL, 'h'},
            {"next-service", required_argument, NULL, 'n'},
            {"out-port", required_argument, NULL, 'o'},
            {"pool-sample-ms", required_argument, NULL, 's'},
            {"first-position", required_argument, NULL, 'p'},
            {NULL, 0, NULL, 0},
        };
        int option;
        unsigned long sample_ms = 0;

        optind = 1;
        while ((option = getopt_long(argc, argv, "", options, NULL)) != -1) {
                if (option == 'a' && !native_spec[0] && strlen(optarg) < sizeof(native_spec)) {
                        strcpy(native_spec, optarg);
                } else if (option == 'h') {
                        host.onvm_hop = true;
                } else if (option == 'n' && host.mode == ADAPTER_FORWARD_UNSET) {
                        host.mode = ADAPTER_FORWARD_TO_NF;
                        host.destination = strtoul(optarg, NULL, 10);
                } else if (option == 'o' && host.mode == ADAPTER_FORWARD_UNSET) {
                        host.mode = ADAPTER_FORWARD_OUT;
                        host.destination = strtoul(optarg, NULL, 10);
                } else if (option == 's') {
                        sample_ms = strtoul(optarg, NULL, 10);
                        if (sample_ms == 0 || sample_ms > 10000)
                                return -1;
                } else if (option == 'p') {
                        first_position = strtoul(optarg, NULL, 10);
                        if (first_position >= ADAPTER_MAX_STAGES)
                                return -1;
                } else {
                        return -1;
                }
        }
        if (host.mode == ADAPTER_FORWARD_UNSET || !native_spec[0] || optind != argc)
                return -1;
        pool_sampler.interval_cycles = sample_ms * (rte_get_tsc_hz() / 1000);
        return 0;
}

static int
open_stages(void) {
        uintptr_t base;
        uint64_t length;
        char spec[sizeof(native_spec)];
        char *saveptr = NULL;
        char *token;

        host.pool = rte_mempool_lookup(PKTMBUF_POOL_NAME);
        if (!host.pool || adapter_pool_region(host.pool, &base, &length) != 0) {
                fprintf(stderr, "packet pool is not one registrable region\n");
                return -1;
        }
        if (xpm_native_register_builtin(base) != 0)
                return -1;
        strcpy(spec, native_spec);
        for (token = strtok_r(spec, ",", &saveptr); token; token = strtok_r(NULL, ",", &saveptr)) {
                if (host.stage_count == ADAPTER_MAX_STAGES)
                        return -1;
                host.stages[host.stage_count] =
                        xpm_native_stage_open(token, (uint16_t)(first_position + host.stage_count), base, length);
                if (!host.stages[host.stage_count]) {
                        fprintf(stderr, "unknown or failed XPM native NF type: %s\n", token);
                        return -1;
                }
                host.stage_count++;
        }
        printf("{\"xpm_adapter_ready\":true,\"stages\":%u,\"native\":\"%s\",\"onvm_hop\":%s,"
               "\"pool\":\"%s\",\"pool_size\":%u,\"region_base\":\"0x%" PRIxPTR "\","
               "\"region_bytes\":%" PRIu64 "}\n", host.stage_count, native_spec,
               host.onvm_hop ? "true" : "false", host.pool->name, host.pool->size, base, length);
        fflush(stdout);
        return host.stage_count ? 0 : -1;
}

static int
packet_handler(struct rte_mbuf *pkt, struct onvm_pkt_meta *meta,
               __attribute__((unused)) struct onvm_nf_local_ctx *ctx) {
        switch (adapter_host_process(&host, pkt)) {
        case ADAPTER_DECISION_TO_NF:
                meta->action = ONVM_NF_ACTION_TONF;
                meta->destination = host.destination;
                break;
        case ADAPTER_DECISION_OUT:
                meta->action = ONVM_NF_ACTION_OUT;
                meta->destination = host.destination;
                break;
        default:
                meta->action = ONVM_NF_ACTION_DROP;
                break;
        }
        return 0;
}

/* Called once per NF loop iteration (per burst), not per packet. */
static int
sample_pool(__attribute__((unused)) struct onvm_nf_local_ctx *ctx) {
        uint64_t now = rte_get_tsc_cycles();
        uint64_t in_use;
        unsigned bucket;

        if (now < pool_sampler.next)
                return 0;
        pool_sampler.next = now + pool_sampler.interval_cycles;
        in_use = (uint64_t)host.pool->size - rte_mempool_avail_count(host.pool);
        if (pool_sampler.samples == 0 || in_use < pool_sampler.in_use_min)
                pool_sampler.in_use_min = in_use;
        if (in_use > pool_sampler.in_use_max)
                pool_sampler.in_use_max = in_use;
        pool_sampler.in_use_sum += in_use;
        pool_sampler.samples++;
        bucket = (unsigned)(in_use * POOL_BUCKETS / (host.pool->size + 1u));
        pool_sampler.histogram[bucket < POOL_BUCKETS ? bucket : POOL_BUCKETS - 1]++;
        return 0;
}

static void
print_final(uint16_t service) {
        unsigned i;

        printf("{\"xpm_adapter_nf\":true,\"service\":%u,\"mode\":\"%s\",\"destination\":%" PRIu32
               ",\"onvm_hop\":%s,\"packets\":%" PRIu64 ",\"onvm_benchmark_packets\":%" PRIu64
               ",\"onvm_hop_failures\":%" PRIu64 ",\"unsupported_mbuf\":%" PRIu64
               ",\"foreign_pool\":%" PRIu64 ",\"native_drops\":%" PRIu64 ",\"to_nf\":%" PRIu64
               ",\"out\":%" PRIu64 ",\"stages\":[",
               service, host.mode == ADAPTER_FORWARD_TO_NF ? "next" : "out", host.destination,
               host.onvm_hop ? "true" : "false", host.packets, host.onvm_benchmark_packets,
               host.onvm_hop_failures, host.unsupported_mbuf, host.foreign_pool,
               host.native_drops, host.to_nf, host.out);
        for (i = 0; i < host.stage_count; i++) {
                struct xpm_native_stage_stats stats;
                xpm_native_stage_stats(host.stages[i], &stats);
                printf("%s{\"type\":\"%s\",\"position\":%u,\"packets\":%" PRIu64
                       ",\"benchmark_packets\":%" PRIu64 ",\"hop_failures\":%" PRIu64
                       ",\"outside_umem\":%" PRIu64 ",\"drop\":%" PRIu64 ",\"next\":%" PRIu64
                       ",\"tonf\":%" PRIu64 ",\"out\":%" PRIu64 "}", i ? "," : "",
                       xpm_native_stage_type(host.stages[i]), xpm_native_stage_position(host.stages[i]),
                       stats.packets, stats.benchmark_packets, stats.hop_failures, stats.outside_umem,
                       stats.verdict[0], stats.verdict[1], stats.verdict[2], stats.verdict[3]);
        }
        printf("]}\n");
        if (pool_sampler.interval_cycles) {
                printf("{\"xpm_adapter_pool\":true,\"service\":%u,\"pool_size\":%u,\"samples\":%" PRIu64
                       ",\"interval_ms\":%" PRIu64 ",\"in_use_min\":%" PRIu64 ",\"in_use_max\":%" PRIu64
                       ",\"in_use_mean\":%.3f,\"histogram_buckets\":%u,\"histogram\":[",
                       service, host.pool->size, pool_sampler.samples,
                       pool_sampler.interval_cycles / (rte_get_tsc_hz() / 1000),
                       pool_sampler.in_use_min, pool_sampler.in_use_max,
                       pool_sampler.samples ? (double)pool_sampler.in_use_sum / pool_sampler.samples : 0.0,
                       POOL_BUCKETS);
                for (i = 0; i < POOL_BUCKETS; i++)
                        printf("%s%" PRIu64, i ? "," : "", pool_sampler.histogram[i]);
                printf("]}\n");
        }
        /* Same final line shape as the stock benchmark NF. */
        printf("AMMA_NF_FINAL mode=%s destination=%" PRIu32 " packets=%" PRIu64
               " benchmark_packets=%" PRIu64 " hop_failures=%" PRIu64 "\n",
               host.mode == ADAPTER_FORWARD_TO_NF ? "next" : "out", host.destination, host.packets,
               adapter_host_benchmark_packets(&host), adapter_host_hop_failures(&host));
        fflush(stdout);
}

int
main(int argc, char **argv) {
        struct onvm_nf_local_ctx *ctx = onvm_nflib_init_nf_local_ctx();
        struct onvm_nf_function_table *functions = onvm_nflib_init_nf_function_table();
        uint16_t service;
        unsigned i;
        int offset;
        int failed;

        onvm_nflib_start_signal_handler(ctx, NULL);
        functions->pkt_handler = packet_handler;
        offset = onvm_nflib_init(argc, argv, NF_TAG, ctx, functions);
        if (offset < 0) {
                onvm_nflib_stop(ctx);
                return offset == ONVM_SIGNAL_TERMINATION ? 0 : 1;
        }
        argc -= offset;
        argv += offset;
        if (parse_app_args(argc, argv) != 0 || open_stages() != 0) {
                fprintf(stderr, "usage: -- --native TYPE[,TYPE...] [--onvm-hop] "
                                "(--next-service N | --out-port P) [--pool-sample-ms MS] [--first-position N]\n");
                onvm_nflib_stop(ctx);
                return 64;
        }
        if (pool_sampler.interval_cycles) {
                pool_sampler.size = host.pool->size;
                functions->user_actions = sample_pool;
        }
        service = ctx->nf->service_id;
        onvm_nflib_run(ctx);
        onvm_nflib_stop(ctx);
        print_final(service);
        failed = adapter_host_hop_failures(&host) || host.unsupported_mbuf;
        for (i = 0; i < host.stage_count; i++)
                xpm_native_stage_close(host.stages[i]);
        return failed ? 1 : 0;
}
