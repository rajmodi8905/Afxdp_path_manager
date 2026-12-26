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
#include <unistd.h>
#include <rte_ethdev.h>
#include <rte_memzone.h>
#include <rte_mempool.h>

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
struct rte_mempool *__real_rte_mempool_create(const char *, unsigned, unsigned, unsigned, unsigned,
                                              rte_mempool_ctor_t *, void *, rte_mempool_obj_cb_t *,
                                              void *, int, unsigned);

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

/* The pinned PMD posts each mempool object as one unaligned UMEM chunk of
 * rte_mempool_calc_obj_size() bytes. With the IOMMU translating DMA, the
 * kernel rejects a chunk that crosses a 4 KiB page boundary (its pages are not
 * DMA-contiguous) and drops the fill descriptor without returning it; the PMD
 * refills only what it receives, so RX starves after about a thousand frames.
 * ONVM's 2368-byte packet objects cross pages, so give the packet pool the
 * frame geometry the AF_XDP manager under test uses: one page-aligned 4 KiB
 * object per page. Element count, cache, constructors and flags are kept. */
#define BASELINE_PACKET_POOL "MProc_pktmbuf_pool"

static bool
any_af_xdp_port(void) {
        struct rte_eth_dev_info info;
        uint16_t port;
        RTE_ETH_FOREACH_DEV(port) {
                if (is_af_xdp(port, &info))
                        return true;
        }
        return false;
}

static void
free_page_aligned_zone(struct rte_mempool_memhdr *memhdr __rte_unused, void *zone) {
        rte_memzone_free(zone);
}

struct rte_mempool *
__wrap_rte_mempool_create(const char *name, unsigned elements, unsigned element_size,
                          unsigned cache_size, unsigned private_size,
                          rte_mempool_ctor_t *pool_init, void *pool_init_argument,
                          rte_mempool_obj_cb_t *object_init, void *object_init_argument,
                          int socket, unsigned flags) {
        const size_t page = (size_t)getpagesize();
        struct rte_mempool_objsz size;
        const struct rte_memzone *zone;
        struct rte_mempool *pool;
        char zone_name[RTE_MEMZONE_NAMESIZE];
        unsigned page_flags = flags | MEMPOOL_F_NO_SPREAD;
        unsigned page_element_size;
        uint32_t object_size;
        const char *operations;
        int populated;

        if (!name || strcmp(name, BASELINE_PACKET_POOL) != 0 || !any_af_xdp_port())
                return __real_rte_mempool_create(name, elements, element_size, cache_size, private_size,
                                                 pool_init, pool_init_argument, object_init,
                                                 object_init_argument, socket, flags);
        if (flags & (MEMPOOL_F_NO_IOVA_CONTIG | MEMPOOL_F_NO_CACHE_ALIGN)) {
                rte_errno = EINVAL;
                return NULL;
        }
        object_size = rte_mempool_calc_obj_size(element_size, page_flags, &size);
        if (object_size > page || size.header_size + size.trailer_size >= page) {
                rte_errno = EINVAL;
                return NULL;
        }
        page_element_size = (unsigned)(page - size.header_size - size.trailer_size);
        pool = rte_mempool_create_empty(name, elements, page_element_size, cache_size, private_size,
                                        socket, page_flags);
        if (!pool)
                return NULL;
        if (rte_mempool_calc_obj_size(pool->elt_size, pool->flags, NULL) != page)
                goto invalid;
        /* The operations rte_mempool_create() selects for these flags. */
        if ((flags & MEMPOOL_F_SP_PUT) && (flags & MEMPOOL_F_SC_GET))
                operations = "ring_sp_sc";
        else if (flags & MEMPOOL_F_SP_PUT)
                operations = "ring_sp_mc";
        else if (flags & MEMPOOL_F_SC_GET)
                operations = "ring_mp_sc";
        else
                operations = "ring_mp_mc";
        if (rte_mempool_set_ops_byname(pool, operations, NULL) != 0)
                goto invalid;
        if (pool_init)
                pool_init(pool, pool_init_argument);
        snprintf(zone_name, sizeof(zone_name), "%s_pg", name);
        zone = rte_memzone_reserve_aligned(zone_name, (size_t)elements * page, socket, 0, page);
        if (!zone)
                goto fail;
        populated = rte_mempool_populate_virt(pool, zone->addr, zone->len, page,
                                              free_page_aligned_zone, (void *)(uintptr_t)zone);
        if (populated < 0 || (unsigned)populated != elements) {
                if (populated <= 0)
                        rte_memzone_free(zone);
                goto invalid;
        }
        if (object_init)
                rte_mempool_obj_iter(pool, object_init, object_init_argument);
        printf("{\"baseline_packet_pool_geometry\":true,\"pool\":\"%s\",\"objects\":%u,"
               "\"requested_object_bytes\":%u,\"applied_object_bytes\":%zu,\"header_bytes\":%u,"
               "\"element_bytes\":%u,\"page_bytes\":%zu,\"base_page_aligned\":%s,\"chunks\":%u,"
               "\"operations\":\"%s\"}\n", name, elements, object_size, page, size.header_size,
               pool->elt_size, page,
               ((uintptr_t)STAILQ_FIRST(&pool->mem_list)->addr % page) == 0 ? "true" : "false",
               pool->nb_mem_chunks, operations);
        fflush(stdout);
        return pool;
invalid:
        rte_errno = EINVAL;
fail:
        rte_mempool_free(pool);
        return NULL;
}
