// SPDX-License-Identifier: BSD-3-Clause
#include <errno.h>
#include <getopt.h>
#include <inttypes.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include <rte_cycles.h>
#include <rte_eal.h>
#include <rte_ethdev.h>
#include <rte_ether.h>
#include <rte_launch.h>
#include <rte_lcore.h>
#include <rte_mbuf.h>

#include "../../common/bench_packet.h"

#define RX_DESC 1024
#define TX_DESC 1024
#define BURST_SIZE 64
#define MEMPOOL_CACHE 256
#define BENCH_PATH_ID 2

struct app_stats {
    volatile uint64_t rx_packets;
    volatile uint64_t tx_packets;
    volatile uint64_t tx_drops;
    volatile uint64_t valid_packets;
    volatile uint64_t wrong_magic;
    volatile uint64_t wrong_path_id;
    volatile uint64_t wrong_hop_count;
    volatile uint64_t duplicates;
    volatile uint64_t out_of_order;
    volatile uint64_t missing_sequences;
};

static volatile sig_atomic_t stop;
static struct app_stats stats;
static uint16_t port_id;
static const char *stats_path;
static unsigned int duration_seconds = 10;
static bool sequence_started;
static uint32_t expected_sequence;
static uint32_t previous_sequence;

static void
handle_signal(int signal_number)
{
    (void)signal_number;
    stop = 1;
}

static void
validate_packet(struct rte_mbuf *packet)
{
    struct rte_ether_hdr *ethernet;
    struct bench_hdr *header;
    unsigned int errors;
    uint32_t sequence;
    int32_t delta;

    if (rte_pktmbuf_data_len(packet) <
        sizeof(struct rte_ether_hdr) + sizeof(struct bench_hdr))
        return;
    ethernet = rte_pktmbuf_mtod(packet, struct rte_ether_hdr *);
    if (rte_be_to_cpu_16(ethernet->ether_type) != BENCH_ETHERTYPE)
        return;
    header = (struct bench_hdr *)(ethernet + 1);
    errors = bench_hdr_validate(header, BENCH_PATH_ID, 0);
    if (errors & BENCH_HDR_WRONG_MAGIC)
        stats.wrong_magic++;
    if (errors & BENCH_HDR_WRONG_PATH)
        stats.wrong_path_id++;
    if (errors & BENCH_HDR_WRONG_HOPS)
        stats.wrong_hop_count++;
    if (errors != BENCH_HDR_OK)
        return;

    stats.valid_packets++;
    sequence = bench_hdr_sequence(header);
    if (!sequence_started) {
        sequence_started = true;
        expected_sequence = sequence;
        previous_sequence = sequence;
    }
    if (sequence == expected_sequence) {
        expected_sequence++;
    } else {
        delta = (int32_t)(sequence - expected_sequence);
        if (sequence == previous_sequence)
            stats.duplicates++;
        else if (delta < 0)
            stats.out_of_order++;
        else {
            stats.missing_sequences += (uint32_t)delta;
            expected_sequence = sequence + 1;
        }
    }
    previous_sequence = sequence;
}

static int
forward_loop(void *unused)
{
    struct rte_mbuf *packets[BURST_SIZE];

    (void)unused;
    while (!stop) {
        uint16_t received = rte_eth_rx_burst(port_id, 0, packets, BURST_SIZE);
        uint16_t sent;

        if (received == 0)
            continue;
        stats.rx_packets += received;
        for (uint16_t index = 0; index < received; index++) {
            struct rte_ether_hdr *ethernet =
                rte_pktmbuf_mtod(packets[index], struct rte_ether_hdr *);
            struct rte_ether_addr temporary;

            validate_packet(packets[index]);
            rte_ether_addr_copy(&ethernet->s_addr, &temporary);
            rte_ether_addr_copy(&ethernet->d_addr, &ethernet->s_addr);
            rte_ether_addr_copy(&temporary, &ethernet->d_addr);
        }
        sent = rte_eth_tx_burst(port_id, 0, packets, received);
        stats.tx_packets += sent;
        stats.tx_drops += received - sent;
        for (uint16_t index = sent; index < received; index++)
            rte_pktmbuf_free(packets[index]);
    }
    return 0;
}

static int
write_stats(void)
{
    FILE *stream = fopen(stats_path, "w");

    if (!stream) {
        fprintf(stderr, "cannot write %s: %s\n", stats_path, strerror(errno));
        return -1;
    }
    fprintf(stream,
            "{\n"
            "  \"port_id\": %u,\n"
            "  \"rx_packets\": %" PRIu64 ",\n"
            "  \"tx_packets\": %" PRIu64 ",\n"
            "  \"tx_drops\": %" PRIu64 ",\n"
            "  \"valid_packets\": %" PRIu64 ",\n"
            "  \"wrong_magic\": %" PRIu64 ",\n"
            "  \"wrong_path_id\": %" PRIu64 ",\n"
            "  \"wrong_hop_count\": %" PRIu64 ",\n"
            "  \"duplicates\": %" PRIu64 ",\n"
            "  \"out_of_order_packets\": %" PRIu64 ",\n"
            "  \"missing_sequence_numbers\": %" PRIu64 "\n"
            "}\n",
            port_id, stats.rx_packets, stats.tx_packets, stats.tx_drops,
            stats.valid_packets, stats.wrong_magic, stats.wrong_path_id,
            stats.wrong_hop_count, stats.duplicates, stats.out_of_order,
            stats.missing_sequences);
    return fclose(stream);
}

static int
parse_app_args(int argc, char **argv)
{
    static const struct option options[] = {
        {"duration", required_argument, NULL, 'd'},
        {"stats", required_argument, NULL, 's'},
        {NULL, 0, NULL, 0},
    };
    int option;

    optind = 1;
    while ((option = getopt_long(argc, argv, "d:s:", options, NULL)) != -1) {
        char *end = NULL;
        unsigned long value;

        switch (option) {
        case 'd':
            value = strtoul(optarg, &end, 10);
            if (!end || *end != '\0' || value == 0 || value > UINT32_MAX)
                return -1;
            duration_seconds = (unsigned int)value;
            break;
        case 's':
            stats_path = optarg;
            break;
        default:
            return -1;
        }
    }
    return stats_path ? 0 : -1;
}

static int
port_initialize(struct rte_mempool *pool)
{
    struct rte_eth_conf configuration = {};
    struct rte_eth_dev_info device_info;
    struct rte_eth_rxconf rx_configuration;
    struct rte_eth_txconf tx_configuration;
    uint16_t rx_desc = RX_DESC;
    uint16_t tx_desc = TX_DESC;
    int result;

    result = rte_eth_dev_info_get(port_id, &device_info);
    if (result != 0)
        return result;
    if (device_info.tx_offload_capa & DEV_TX_OFFLOAD_MBUF_FAST_FREE)
        configuration.txmode.offloads |= DEV_TX_OFFLOAD_MBUF_FAST_FREE;
    result = rte_eth_dev_configure(port_id, 1, 1, &configuration);
    if (result < 0)
        return result;
    result = rte_eth_dev_adjust_nb_rx_tx_desc(port_id, &rx_desc, &tx_desc);
    if (result < 0)
        return result;

    rx_configuration = device_info.default_rxconf;
    rx_configuration.offloads = configuration.rxmode.offloads;
    result = rte_eth_rx_queue_setup(
        port_id, 0, rx_desc, rte_eth_dev_socket_id(port_id),
        &rx_configuration, pool);
    if (result < 0)
        return result;

    tx_configuration = device_info.default_txconf;
    tx_configuration.offloads = configuration.txmode.offloads;
    result = rte_eth_tx_queue_setup(
        port_id, 0, tx_desc, rte_eth_dev_socket_id(port_id),
        &tx_configuration);
    if (result < 0)
        return result;
    result = rte_eth_dev_start(port_id);
    if (result < 0)
        return result;
    result = rte_eth_promiscuous_enable(port_id);
    if (result != 0)
        return result;
    return 0;
}

int
main(int argc, char **argv)
{
    struct rte_mempool *pool;
    struct rte_eth_link link;
    unsigned int worker;
    int eal_arguments;
    int result = EXIT_FAILURE;

    eal_arguments = rte_eal_init(argc, argv);
    if (eal_arguments < 0)
        rte_exit(EXIT_FAILURE, "invalid EAL arguments\n");
    argc -= eal_arguments;
    argv += eal_arguments;
    if (parse_app_args(argc, argv) != 0)
        rte_exit(EXIT_FAILURE, "usage: --duration SEC --stats FILE\n");
    if (rte_eth_dev_count_avail() != 1)
        rte_exit(EXIT_FAILURE, "exactly one allowlisted DPDK port is required\n");
    port_id = 0;

    worker = rte_get_next_lcore(rte_lcore_id(), 1, 0);
    if (worker >= RTE_MAX_LCORE)
        rte_exit(EXIT_FAILURE, "one worker lcore is required\n");
    pool = rte_pktmbuf_pool_create(
        "b1_dpdk_pool", 8192, MEMPOOL_CACHE, 0,
        RTE_MBUF_DEFAULT_BUF_SIZE, rte_socket_id());
    if (!pool)
        rte_exit(EXIT_FAILURE, "cannot create mbuf pool: %s\n", rte_strerror(rte_errno));
    if (port_initialize(pool) != 0)
        rte_exit(EXIT_FAILURE, "cannot initialize port 0\n");

    memset(&link, 0, sizeof(link));
    rte_eth_link_get_nowait(port_id, &link);
    if (!link.link_status)
        rte_exit(EXIT_FAILURE, "DPDK port link is down\n");
    signal(SIGINT, handle_signal);
    signal(SIGTERM, handle_signal);
    if (rte_eal_remote_launch(forward_loop, NULL, worker) != 0)
        rte_exit(EXIT_FAILURE, "cannot launch forwarding worker\n");

    printf("READY port=%u worker=%u queues=1\n", port_id, worker);
    fflush(stdout);
    for (unsigned int second = 0; second < duration_seconds && !stop; second++)
        sleep(1);
    stop = 1;
    if (rte_eal_wait_lcore(worker) < 0)
        goto cleanup;
    if (write_stats() != 0)
        goto cleanup;
    result = EXIT_SUCCESS;

cleanup:
    rte_eth_dev_stop(port_id);
    rte_eth_dev_close(port_id);
    rte_eal_cleanup();
    return result;
}
