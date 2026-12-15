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
#include <time.h>
#include <unistd.h>

#include <rte_eal.h>
#include <rte_ethdev.h>
#include <rte_ether.h>
#include <rte_kni.h>
#include <rte_mbuf.h>

#include "../../common/bench_packet.h"

#define KNI_NAME "amma_kni0"
#define KNI_RECIRC_PATH 10
#define RX_DESC 1024
#define TX_DESC 1024
#define BURST_SIZE 64
#define MEMPOOL_CACHE 256

struct app_stats {
    uint64_t dpdk_rx_packets;
    uint64_t ambient_packets;
    uint64_t benchmark_packets;
    uint64_t nf1_packets;
    uint64_t nf2_packets;
    uint64_t kni_enqueued;
    uint64_t kni_enqueue_drops;
    uint64_t kernel_to_userspace_packets;
    uint64_t wrong_magic;
    uint64_t wrong_path_id;
    uint64_t wrong_hop_count;
    uint64_t hop_failures;
    uint64_t duplicates;
    uint64_t out_of_order_packets;
    uint64_t missing_sequence_numbers;
};

static volatile sig_atomic_t stop;
static struct app_stats stats;
static const char *stats_path;
static unsigned int duration_seconds = 60;
static struct rte_ether_addr egress_source_mac;
static bool egress_source_set;
static bool sequence_started;
static uint32_t expected_sequence;
static uint32_t previous_sequence;

static void
handle_signal(int signal_number)
{
    (void)signal_number;
    stop = 1;
}

static int
config_network_if(uint16_t port_id, uint8_t if_up)
{
    printf("{\"kni_link_request\":\"%s\",\"port_id\":%u}\n",
           if_up ? "up" : "down", port_id);
    fflush(stdout);
    return 0;
}

static int
parse_args(int argc, char **argv)
{
    static const struct option options[] = {
        {"duration", required_argument, NULL, 'd'},
        {"stats", required_argument, NULL, 's'},
        {"egress-source-mac", required_argument, NULL, 'm'},
        {NULL, 0, NULL, 0},
    };
    int option;

    optind = 1;
    while ((option = getopt_long(argc, argv, "d:s:m:", options, NULL)) != -1) {
        char *end = NULL;
        unsigned long value;

        if (option == 's') {
            stats_path = optarg;
            continue;
        }
        if (option == 'm') {
            unsigned int octets[RTE_ETHER_ADDR_LEN];
            if (sscanf(optarg, "%x:%x:%x:%x:%x:%x",
                       &octets[0], &octets[1], &octets[2],
                       &octets[3], &octets[4], &octets[5]) !=
                RTE_ETHER_ADDR_LEN)
                return -1;
            for (unsigned int index = 0; index < RTE_ETHER_ADDR_LEN; index++) {
                if (octets[index] > UINT8_MAX)
                    return -1;
                egress_source_mac.addr_bytes[index] = (uint8_t)octets[index];
            }
            egress_source_set = true;
            continue;
        }
        if (option != 'd')
            return -1;
        value = strtoul(optarg, &end, 10);
        if (!end || *end != '\0' || value == 0 || value > UINT32_MAX)
            return -1;
        duration_seconds = (unsigned int)value;
    }
    return stats_path && egress_source_set ? 0 : -1;
}

static int
port_initialize(uint16_t port_id, struct rte_mempool *pool)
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
    result = rte_eth_rx_queue_setup(port_id, 0, rx_desc,
                                    rte_eth_dev_socket_id(port_id),
                                    &rx_configuration, pool);
    if (result < 0)
        return result;
    tx_configuration = device_info.default_txconf;
    tx_configuration.offloads = configuration.txmode.offloads;
    result = rte_eth_tx_queue_setup(port_id, 0, tx_desc,
                                    rte_eth_dev_socket_id(port_id),
                                    &tx_configuration);
    if (result < 0)
        return result;
    result = rte_eth_dev_start(port_id);
    if (result < 0)
        return result;
    return rte_eth_promiscuous_enable(port_id);
}

static bool
validate_and_advance(struct rte_mbuf *packet)
{
    struct rte_ether_hdr *ethernet;
    struct rte_ether_addr temporary;
    struct bench_hdr *header;
    unsigned int errors;
    uint32_t sequence;
    int32_t delta;

    if (rte_pktmbuf_data_len(packet) <
        sizeof(struct rte_ether_hdr) + sizeof(struct bench_hdr)) {
        stats.ambient_packets++;
        return false;
    }
    ethernet = rte_pktmbuf_mtod(packet, struct rte_ether_hdr *);
    if (rte_be_to_cpu_16(ethernet->ether_type) != BENCH_ETHERTYPE) {
        stats.ambient_packets++;
        return false;
    }
    header = (struct bench_hdr *)(ethernet + 1);
    errors = bench_hdr_validate(header, KNI_RECIRC_PATH, 0);
    if (errors & BENCH_HDR_WRONG_MAGIC)
        stats.wrong_magic++;
    if (errors & BENCH_HDR_WRONG_PATH)
        stats.wrong_path_id++;
    if (errors & BENCH_HDR_WRONG_HOPS)
        stats.wrong_hop_count++;
    if (errors != BENCH_HDR_OK)
        return false;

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
            stats.out_of_order_packets++;
        else {
            stats.missing_sequence_numbers += (uint32_t)delta;
            expected_sequence = sequence + 1;
        }
    }
    previous_sequence = sequence;

    stats.benchmark_packets++;
    if (bench_hdr_increment_hop(header) != 0) {
        stats.hop_failures++;
        return false;
    }
    stats.nf1_packets++;
    if (bench_hdr_increment_hop(header) != 0) {
        stats.hop_failures++;
        return false;
    }
    stats.nf2_packets++;
    rte_ether_addr_copy(&ethernet->s_addr, &temporary);
    rte_ether_addr_copy(&ethernet->d_addr, &ethernet->s_addr);
    rte_ether_addr_copy(&temporary, &ethernet->d_addr);
    rte_ether_addr_copy(&egress_source_mac, &ethernet->s_addr);
    return true;
}

static int
write_stats(void)
{
    FILE *stream = fopen(stats_path, "w");

    if (!stream)
        return -errno;
    fprintf(stream,
            "{\n"
            "  \"dpdk_rx_packets\": %" PRIu64 ",\n"
            "  \"ambient_packets\": %" PRIu64 ",\n"
            "  \"benchmark_packets\": %" PRIu64 ",\n"
            "  \"nf1_packets\": %" PRIu64 ",\n"
            "  \"nf2_packets\": %" PRIu64 ",\n"
            "  \"kni_enqueued\": %" PRIu64 ",\n"
            "  \"kni_enqueue_drops\": %" PRIu64 ",\n"
            "  \"kernel_to_userspace_packets\": %" PRIu64 ",\n"
            "  \"wrong_magic\": %" PRIu64 ",\n"
            "  \"wrong_path_id\": %" PRIu64 ",\n"
            "  \"wrong_hop_count\": %" PRIu64 ",\n"
            "  \"hop_failures\": %" PRIu64 ",\n"
            "  \"duplicates\": %" PRIu64 ",\n"
            "  \"out_of_order_packets\": %" PRIu64 ",\n"
            "  \"missing_sequence_numbers\": %" PRIu64 "\n"
            "}\n",
            stats.dpdk_rx_packets, stats.ambient_packets,
            stats.benchmark_packets, stats.nf1_packets, stats.nf2_packets,
            stats.kni_enqueued, stats.kni_enqueue_drops,
            stats.kernel_to_userspace_packets, stats.wrong_magic,
            stats.wrong_path_id, stats.wrong_hop_count, stats.hop_failures,
            stats.duplicates, stats.out_of_order_packets,
            stats.missing_sequence_numbers);
    return fclose(stream);
}

int
main(int argc, char **argv)
{
    struct rte_mbuf *packets[BURST_SIZE];
    struct rte_mbuf *kernel_packets[BURST_SIZE];
    struct rte_mempool *pool = NULL;
    struct rte_kni *kni = NULL;
    struct rte_kni_conf kni_conf;
    struct rte_kni_ops kni_ops;
    struct rte_eth_link link;
    uint16_t port_id = 0;
    struct timespec now;
    uint64_t deadline_ns;
    int eal_arguments;
    int result = EXIT_FAILURE;

    eal_arguments = rte_eal_init(argc, argv);
    if (eal_arguments < 0)
        rte_exit(EXIT_FAILURE, "invalid EAL arguments\n");
    argc -= eal_arguments;
    argv += eal_arguments;
    if (parse_args(argc, argv) != 0)
        rte_exit(EXIT_FAILURE,
                 "usage: --duration SEC --stats FILE --egress-source-mac MAC\n");
    if (rte_eth_dev_count_avail() != 1)
        rte_exit(EXIT_FAILURE, "exactly one allowlisted DPDK port is required\n");

    pool = rte_pktmbuf_pool_create("kni_nic_pool", 8192, MEMPOOL_CACHE, 0,
                                   RTE_MBUF_DEFAULT_BUF_SIZE, rte_socket_id());
    if (!pool)
        rte_exit(EXIT_FAILURE, "cannot create packet pool: %s\n",
                 rte_strerror(rte_errno));
    if (port_initialize(port_id, pool) != 0)
        rte_exit(EXIT_FAILURE, "cannot initialize DPDK ingress port\n");
    memset(&link, 0, sizeof(link));
    rte_eth_link_get_nowait(port_id, &link);
    if (!link.link_status)
        rte_exit(EXIT_FAILURE, "DPDK ingress link is down\n");

    if (rte_kni_init(1) != 0)
        rte_exit(EXIT_FAILURE, "cannot initialize KNI subsystem\n");
    memset(&kni_conf, 0, sizeof(kni_conf));
    snprintf(kni_conf.name, sizeof(kni_conf.name), "%s", KNI_NAME);
    kni_conf.group_id = port_id;
    /* Keep kernel KNI work inside the measured NUMA-local DUT CPU budget. */
    kni_conf.core_id = 29;
    kni_conf.force_bind = 1;
    kni_conf.mbuf_size = RTE_MBUF_DEFAULT_BUF_SIZE;
    kni_conf.mtu = 1500;
    kni_conf.min_mtu = 68;
    kni_conf.max_mtu = 1500;
    kni_conf.mac_addr[0] = 0x02;
    kni_conf.mac_addr[1] = 0x41;
    kni_conf.mac_addr[2] = 0x4d;
    kni_conf.mac_addr[3] = 0x4d;
    kni_conf.mac_addr[4] = 0x41;
    kni_conf.mac_addr[5] = 0x14;
    memset(&kni_ops, 0, sizeof(kni_ops));
    kni_ops.port_id = port_id;
    kni_ops.config_network_if = config_network_if;
    kni = rte_kni_alloc(pool, &kni_conf, &kni_ops);
    if (!kni)
        rte_exit(EXIT_FAILURE, "cannot allocate KNI interface\n");

    signal(SIGINT, handle_signal);
    signal(SIGTERM, handle_signal);
    printf("{\"kni_nic_ready\":true,\"interface\":\"%s\","
           "\"recirculation_path_id\":%u,\"duration_seconds\":%u}\n",
           KNI_NAME, KNI_RECIRC_PATH, duration_seconds);
    fflush(stdout);

    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0)
        goto cleanup;
    deadline_ns = (uint64_t)now.tv_sec * UINT64_C(1000000000) +
                  (uint64_t)now.tv_nsec +
                  (uint64_t)duration_seconds * UINT64_C(1000000000);
    while (!stop) {
        uint64_t now_ns;
        uint16_t received;
        uint16_t from_kernel;

        if (clock_gettime(CLOCK_MONOTONIC, &now) != 0)
            break;
        now_ns = (uint64_t)now.tv_sec * UINT64_C(1000000000) +
                 (uint64_t)now.tv_nsec;
        if (now_ns >= deadline_ns)
            break;

        (void)rte_kni_handle_request(kni);
        from_kernel = rte_kni_rx_burst(kni, kernel_packets, BURST_SIZE);
        stats.kernel_to_userspace_packets += from_kernel;
        for (uint16_t index = 0; index < from_kernel; index++)
            rte_pktmbuf_free(kernel_packets[index]);

        received = rte_eth_rx_burst(port_id, 0, packets, BURST_SIZE);
        if (received == 0) {
            usleep(1);
            continue;
        }
        stats.dpdk_rx_packets += received;
        for (uint16_t index = 0; index < received; index++) {
            if (!validate_and_advance(packets[index])) {
                rte_pktmbuf_free(packets[index]);
                continue;
            }
            if (rte_kni_tx_burst(kni, &packets[index], 1) == 1)
                stats.kni_enqueued++;
            else {
                stats.kni_enqueue_drops++;
                rte_pktmbuf_free(packets[index]);
            }
        }
    }
    printf("{\"kni_nic_exit\":true,\"signal_stop\":%s}\n",
           stop ? "true" : "false");
    fflush(stdout);
    if (write_stats() != 0) {
        fprintf(stderr, "cannot write stats %s: %s\n",
                stats_path, strerror(errno));
        goto cleanup;
    }
    result = EXIT_SUCCESS;

cleanup:
    if (kni)
        (void)rte_kni_release(kni);
    rte_kni_close();
    rte_eth_dev_stop(port_id);
    rte_eth_dev_close(port_id);
    (void)rte_eal_cleanup();
    return result;
}
