/* SPDX-License-Identifier: BSD-3-Clause
 * Initialization/teardown adapters; the PMD packet path is unchanged.
 */
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <linux/if_xdp.h>
#include <bpf/xsk.h>
#include <rte_ethdev.h>

int __real_rte_eth_dev_configure(uint16_t, uint16_t, uint16_t, const struct rte_eth_conf *);
int __real_rte_eth_dev_adjust_nb_rx_tx_desc(uint16_t, uint16_t *, uint16_t *);
int __real_rte_eth_rx_queue_setup(uint16_t, uint16_t, uint16_t, unsigned int,
                                  const struct rte_eth_rxconf *, struct rte_mempool *);
int __real_rte_eth_tx_queue_setup(uint16_t, uint16_t, uint16_t, unsigned int,
                                  const struct rte_eth_txconf *);
int __real_xsk_socket__create(struct xsk_socket **, const char *, __u32,
                             struct xsk_umem *, struct xsk_ring_cons *,
                             struct xsk_ring_prod *, const struct xsk_socket_config *);
void __real_xsk_socket__delete(struct xsk_socket *);

static struct xsk_socket *tracked[8];
static bool exit_registered;

static void
snapshot(struct xsk_socket *socket, const char *phase) {
        struct xdp_options options = {0};
        struct xdp_statistics statistics = {0};
        socklen_t option_size = sizeof(options), statistic_size = sizeof(statistics);
        int fd = xsk_socket__fd(socket);
        int option_result = getsockopt(fd, SOL_XDP, XDP_OPTIONS, &options, &option_size);
        int statistic_result = getsockopt(fd, SOL_XDP, XDP_STATISTICS, &statistics, &statistic_size);
        printf("{\"af_xdp_pmd_socket\":true,\"phase\":\"%s\",\"fd\":%d,"
               "\"options_supported\":%s,\"zero_copy\":%s,\"statistics_supported\":%s,"
               "\"rx_dropped\":%llu,\"rx_invalid_descs\":%llu,\"tx_invalid_descs\":%llu,"
               "\"rx_ring_full\":%llu}\n", phase, fd,
               option_result == 0 ? "true" : "false",
               option_result == 0 && (options.flags & XDP_OPTIONS_ZEROCOPY) ? "true" : "false",
               statistic_result == 0 ? "true" : "false",
               (unsigned long long)statistics.rx_dropped,
               (unsigned long long)statistics.rx_invalid_descs,
               (unsigned long long)statistics.tx_invalid_descs,
               (unsigned long long)statistics.rx_ring_full);
        fflush(stdout);
}

static void
snapshot_remaining(void) {
        for (unsigned i = 0; i < sizeof(tracked) / sizeof(tracked[0]); i++)
                if (tracked[i])
                        snapshot(tracked[i], "process-exit");
}

int
__wrap_xsk_socket__create(struct xsk_socket **socket, const char *interface,
                         __u32 queue, struct xsk_umem *umem,
                         struct xsk_ring_cons *rx, struct xsk_ring_prod *tx,
                         const struct xsk_socket_config *configuration) {
        struct xsk_socket_config compatible;
        struct xdp_options options = {0};
        socklen_t size = sizeof(options);
        int result;
        if (!configuration || queue != 0)
                return -EINVAL;
        compatible = *configuration;
        compatible.bind_flags &= ~XDP_COPY;
        compatible.bind_flags |= XDP_ZEROCOPY;
        result = __real_xsk_socket__create(socket, interface, queue, umem, rx, tx, &compatible);
        if (result)
                return result;
        if (getsockopt(xsk_socket__fd(*socket), SOL_XDP, XDP_OPTIONS, &options, &size) != 0 ||
            !(options.flags & XDP_OPTIONS_ZEROCOPY)) {
                __real_xsk_socket__delete(*socket);
                *socket = NULL;
                return -EOPNOTSUPP;
        }
        for (unsigned i = 0; i < sizeof(tracked) / sizeof(tracked[0]); i++) {
                if (!tracked[i]) {
                        tracked[i] = *socket;
                        if (!exit_registered) {
                                atexit(snapshot_remaining);
                                exit_registered = true;
                        }
                        snapshot(*socket, "created");
                        return 0;
                }
        }
        __real_xsk_socket__delete(*socket);
        *socket = NULL;
        return -ENOSPC;
}

void
__wrap_xsk_socket__delete(struct xsk_socket *socket) {
        for (unsigned i = 0; i < sizeof(tracked) / sizeof(tracked[0]); i++) {
                if (tracked[i] == socket && socket) {
                        snapshot(socket, "before-delete");
                        tracked[i] = NULL;
                }
        }
        __real_xsk_socket__delete(socket);
}

int
__wrap_rte_eth_dev_configure(uint16_t port, uint16_t rx_queues, uint16_t tx_queues,
                             const struct rte_eth_conf *configuration) {
        struct rte_eth_conf compatible;
        struct rte_eth_dev_info info;
        if (!configuration)
                return __real_rte_eth_dev_configure(port, rx_queues, tx_queues, configuration);
        memset(&info, 0, sizeof(info));
        if (rte_eth_dev_info_get(port, &info) != 0)
                return -EINVAL;
        compatible = *configuration;
        printf("{\"baseline_port_configuration\":true,\"port\":%u,\"driver\":\"%s\","
               "\"rx_queues\":%u,\"tx_queues\":%u}\n", port,
               info.driver_name ? info.driver_name : "unknown", rx_queues, tx_queues);
        if (info.driver_name && strcmp(info.driver_name, "net_af_xdp") == 0) {
                if (rx_queues != 1 || tx_queues != 1)
                        return -EINVAL;
                compatible.rxmode.mq_mode = ETH_MQ_RX_NONE;
                compatible.rx_adv_conf.rss_conf.rss_hf = 0;
                compatible.rx_adv_conf.rss_conf.rss_key = NULL;
                compatible.rx_adv_conf.rss_conf.rss_key_len = 0;
                /* Pristine ONVM requests RX/TX checksum offloads that the AF_XDP
                 * PMD does not implement (capabilities 0); rte_eth_dev_configure
                 * rejects any offload outside the advertised capabilities. */
                compatible.rxmode.offloads &= info.rx_offload_capa;
                compatible.txmode.offloads &= info.tx_offload_capa;
                printf("{\"baseline_offload_configuration\":true,\"port\":%u,\"scope\":\"port\","
                       "\"rx_requested\":%llu,\"rx_applied\":%llu,\"tx_requested\":%llu,\"tx_applied\":%llu}\n",
                       port, (unsigned long long)configuration->rxmode.offloads,
                       (unsigned long long)compatible.rxmode.offloads,
                       (unsigned long long)configuration->txmode.offloads,
                       (unsigned long long)compatible.txmode.offloads);
        } else if (compatible.rx_adv_conf.rss_conf.rss_key &&
                   compatible.rx_adv_conf.rss_conf.rss_key_len == 0) {
                compatible.rx_adv_conf.rss_conf.rss_key_len = 40;
        }
        return __real_rte_eth_dev_configure(port, rx_queues, tx_queues, &compatible);
}

static bool
is_af_xdp(uint16_t port, struct rte_eth_dev_info *info) {
        memset(info, 0, sizeof(*info));
        return rte_eth_dev_info_get(port, info) == 0 && info->driver_name &&
               strcmp(info->driver_name, "net_af_xdp") == 0;
}

/* Queue setup repeats the port's offload request; mask it the same way. */
int
__wrap_rte_eth_rx_queue_setup(uint16_t port, uint16_t queue, uint16_t descriptors, unsigned int socket,
                              const struct rte_eth_rxconf *configuration, struct rte_mempool *pool) {
        struct rte_eth_rxconf compatible;
        struct rte_eth_dev_info info;
        if (!configuration || !is_af_xdp(port, &info))
                return __real_rte_eth_rx_queue_setup(port, queue, descriptors, socket, configuration, pool);
        compatible = *configuration;
        compatible.offloads &= info.rx_offload_capa;
        printf("{\"baseline_offload_configuration\":true,\"port\":%u,\"scope\":\"rx_queue\","
               "\"queue\":%u,\"requested\":%llu,\"applied\":%llu}\n", port, queue,
               (unsigned long long)configuration->offloads, (unsigned long long)compatible.offloads);
        return __real_rte_eth_rx_queue_setup(port, queue, descriptors, socket, &compatible, pool);
}

int
__wrap_rte_eth_tx_queue_setup(uint16_t port, uint16_t queue, uint16_t descriptors, unsigned int socket,
                              const struct rte_eth_txconf *configuration) {
        struct rte_eth_txconf compatible;
        struct rte_eth_dev_info info;
        if (!configuration || !is_af_xdp(port, &info))
                return __real_rte_eth_tx_queue_setup(port, queue, descriptors, socket, configuration);
        compatible = *configuration;
        compatible.offloads &= info.tx_offload_capa;
        printf("{\"baseline_offload_configuration\":true,\"port\":%u,\"scope\":\"tx_queue\","
               "\"queue\":%u,\"requested\":%llu,\"applied\":%llu}\n", port, queue,
               (unsigned long long)configuration->offloads, (unsigned long long)compatible.offloads);
        return __real_rte_eth_tx_queue_setup(port, queue, descriptors, socket, &compatible);
}

int
__wrap_rte_eth_dev_adjust_nb_rx_tx_desc(uint16_t port, uint16_t *rx, uint16_t *tx) {
        int result;
        if (!rx || !tx)
                return -EINVAL;
        *rx = 8192;
        *tx = 8192;
        result = __real_rte_eth_dev_adjust_nb_rx_tx_desc(port, rx, tx);
        if (result)
                return result;
        /* The pinned AF_XDP PMD initially posts 2048 fill entries. Its RX
         * descriptor budget must cover them on mlx5, including prefetch. */
        if (*rx < 2048)
                return -EOPNOTSUPP;
        printf("{\"baseline_descriptor_configuration\":true,\"port\":%u,"
               "\"rx_descriptors\":%u,\"tx_descriptors\":%u}\n", port, *rx, *tx);
        return 0;
}
