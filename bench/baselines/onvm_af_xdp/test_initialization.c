/* SPDX-License-Identifier: BSD-3-Clause */
/* Exercise the real adapter against the pinned SDK ABI without touching NICs. */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <linux/if_xdp.h>
#include <bpf/xsk.h>
#include <stdlib.h>
#include <rte_ethdev.h>
#include <rte_errno.h>
#include <rte_memzone.h>
#include <rte_mempool.h>

int __wrap_rte_eth_dev_configure(uint16_t, uint16_t, uint16_t, const struct rte_eth_conf *);
int __wrap_rte_eth_dev_adjust_nb_rx_tx_desc(uint16_t, uint16_t *, uint16_t *);
int __wrap_xsk_socket__create(struct xsk_socket **, const char *, __u32, struct xsk_umem *,
                             struct xsk_ring_cons *, struct xsk_ring_prod *, const struct xsk_socket_config *);
void __wrap_xsk_socket__delete(struct xsk_socket *);
int __wrap_rte_eth_rx_queue_setup(uint16_t, uint16_t, uint16_t, unsigned int,
                                  const struct rte_eth_rxconf *, struct rte_mempool *);
int __wrap_rte_eth_tx_queue_setup(uint16_t, uint16_t, uint16_t, unsigned int,
                                  const struct rte_eth_txconf *);
struct rte_mempool *__wrap_rte_mempool_create(const char *, unsigned, unsigned, unsigned, unsigned,
                                              rte_mempool_ctor_t *, void *, rte_mempool_obj_cb_t *,
                                              void *, int, unsigned);

static const char *driver = "net_af_xdp";
static bool zero_copy = true;
static int create_result, deleted, configured;
static uint16_t adjusted_rx = 8192, adjusted_tx = 8192;
static struct rte_eth_conf observed;
static struct xsk_socket_config observed_socket;
static struct rte_eth_rxconf observed_rxq;
static struct rte_eth_txconf observed_txq;
static uint64_t rx_capa, tx_capa;
static char socket_storage;

int rte_eth_dev_info_get(uint16_t port, struct rte_eth_dev_info *info) {
        assert(port == 0);
        info->driver_name = driver;
        info->rx_offload_capa = rx_capa;
        info->tx_offload_capa = tx_capa;
        return 0;
}

int __real_rte_eth_rx_queue_setup(uint16_t port, uint16_t queue, uint16_t descriptors, unsigned int socket,
                                  const struct rte_eth_rxconf *conf, struct rte_mempool *pool) {
        (void)descriptors; (void)socket; (void)pool;
        assert(port == 0 && queue == 0);
        observed_rxq = *conf;
        return 0;
}

int __real_rte_eth_tx_queue_setup(uint16_t port, uint16_t queue, uint16_t descriptors, unsigned int socket,
                                  const struct rte_eth_txconf *conf) {
        (void)descriptors; (void)socket;
        assert(port == 0 && queue == 0);
        observed_txq = *conf;
        return 0;
}

int __real_rte_eth_dev_configure(uint16_t port, uint16_t rx, uint16_t tx, const struct rte_eth_conf *conf) {
        assert(port == 0 && rx == 1 && tx == 1);
        configured++;
        observed = *conf;
        return 0;
}

int __real_rte_eth_dev_adjust_nb_rx_tx_desc(uint16_t port, uint16_t *rx, uint16_t *tx) {
        assert(port == 0 && *rx == 8192 && *tx == 8192);
        *rx = adjusted_rx;
        *tx = adjusted_tx;
        return 0;
}

int xsk_socket__fd(const struct xsk_socket *socket) {
        assert(socket == (const struct xsk_socket *)&socket_storage);
        return 14;
}

int getsockopt(int fd, int level, int option, void *value, socklen_t *length) {
        assert(fd == 14 && level == SOL_XDP);
        if (option == XDP_OPTIONS) {
                assert(*length == sizeof(struct xdp_options));
                ((struct xdp_options *)value)->flags = zero_copy ? XDP_OPTIONS_ZEROCOPY : 0;
        } else {
                assert(option == XDP_STATISTICS && *length == sizeof(struct xdp_statistics));
                memset(value, 0, *length);
        }
        return 0;
}

int __real_xsk_socket__create(struct xsk_socket **socket, const char *interface, __u32 queue,
                             struct xsk_umem *umem, struct xsk_ring_cons *rx,
                             struct xsk_ring_prod *tx, const struct xsk_socket_config *config) {
        (void)interface; (void)umem; (void)rx; (void)tx;
        assert(queue == 0);
        observed_socket = *config;
        if (!create_result)
                *socket = (struct xsk_socket *)&socket_storage;
        return create_result;
}

void __real_xsk_socket__delete(struct xsk_socket *socket) {
        assert(socket == (struct xsk_socket *)&socket_storage);
        deleted++;
}

/* Mempool/memzone stubs: model DPDK 20.05's object layout (64-byte header,
 * cache-line elements, no trailer) and record what the adapter asks for. */
RTE_DEFINE_PER_LCORE(int, _rte_errno);
static struct rte_mempool fake_pool, real_pool;
static struct rte_mempool_memhdr fake_chunk;
static struct rte_memzone fake_zone;
static char zone_storage[3 * 4096] __attribute__((aligned(4096)));
static char observed_zone_name[RTE_MEMZONE_NAMESIZE];
static unsigned observed_zone_align, observed_pool_flags, real_creates, zone_frees, pool_frees;
static unsigned pool_inits, object_inits;
static size_t observed_page_size;
static char observed_operations[32];

uint64_t rte_eth_find_next_owned_by(uint16_t port, const uint64_t owner) {
        (void)owner;
        return port == 0 ? 0 : RTE_MAX_ETHPORTS;
}

uint32_t rte_mempool_calc_obj_size(uint32_t element, uint32_t flags, struct rte_mempool_objsz *size) {
        uint32_t aligned = (element + 63u) & ~63u;
        (void)flags;
        if (size) {
                size->elt_size = aligned;
                size->header_size = 64;
                size->trailer_size = 0;
                size->total_size = 64 + aligned;
        }
        return 64 + aligned;
}

struct rte_mempool *rte_mempool_create_empty(const char *name, unsigned elements, unsigned element,
                                             unsigned cache, unsigned private_size, int socket,
                                             unsigned flags) {
        (void)private_size; (void)socket;
        memset(&fake_pool, 0, sizeof(fake_pool));
        snprintf(fake_pool.name, sizeof(fake_pool.name), "%s", name);
        fake_pool.size = elements;
        fake_pool.elt_size = element;
        fake_pool.header_size = 64;
        fake_pool.cache_size = cache;
        fake_pool.flags = flags;
        observed_pool_flags = flags;
        STAILQ_INIT(&fake_pool.mem_list);
        return &fake_pool;
}

int rte_mempool_set_ops_byname(struct rte_mempool *pool, const char *name, void *config) {
        (void)config;
        assert(pool == &fake_pool);
        snprintf(observed_operations, sizeof(observed_operations), "%s", name);
        return 0;
}

const struct rte_memzone *rte_memzone_reserve_aligned(const char *name, size_t length, int socket,
                                                      unsigned flags, unsigned align) {
        (void)socket; (void)flags;
        snprintf(observed_zone_name, sizeof(observed_zone_name), "%s", name);
        observed_zone_align = align;
        assert(length <= sizeof(zone_storage));
        fake_zone.addr = zone_storage;
        fake_zone.len = length;
        return &fake_zone;
}

int rte_memzone_free(const struct rte_memzone *zone) {
        assert(zone == &fake_zone);
        zone_frees++;
        return 0;
}

int rte_mempool_populate_virt(struct rte_mempool *pool, char *address, size_t length, size_t page,
                              rte_mempool_memchunk_free_cb_t *free_callback, void *opaque) {
        unsigned total = 64 + pool->elt_size;
        observed_page_size = page;
        assert(((uintptr_t)address % page) == 0 && length % total == 0);
        fake_chunk.addr = address;
        fake_chunk.len = length;
        fake_chunk.free_cb = free_callback;
        fake_chunk.opaque = opaque;
        STAILQ_INSERT_TAIL(&pool->mem_list, &fake_chunk, next);
        pool->nb_mem_chunks = 1;
        pool->populated_size = (uint32_t)(length / total);
        return (int)pool->populated_size;
}

uint32_t rte_mempool_obj_iter(struct rte_mempool *pool, rte_mempool_obj_cb_t *callback, void *argument) {
        char *base = STAILQ_FIRST(&pool->mem_list)->addr;
        for (uint32_t i = 0; i < pool->populated_size; i++) {
                char *object = base + (size_t)i * (64 + pool->elt_size) + 64;
                /* Every packet object, header included, stays inside one 4 KiB page. */
                assert(((uintptr_t)(object - 64) / 4096) == ((uintptr_t)(object + pool->elt_size - 1) / 4096));
                callback(pool, argument, object, i);
        }
        return pool->populated_size;
}

void rte_mempool_free(struct rte_mempool *pool) {
        struct rte_mempool_memhdr *chunk;
        if (!pool)
                return;
        STAILQ_FOREACH(chunk, &pool->mem_list, next)
                if (chunk->free_cb)
                        chunk->free_cb(chunk, chunk->opaque);
        pool_frees++;
}

struct rte_mempool *__real_rte_mempool_create(const char *name, unsigned elements, unsigned element,
                                              unsigned cache, unsigned private_size,
                                              rte_mempool_ctor_t *pool_init, void *pool_argument,
                                              rte_mempool_obj_cb_t *object_init, void *object_argument,
                                              int socket, unsigned flags) {
        (void)name; (void)elements; (void)element; (void)cache; (void)private_size; (void)pool_init;
        (void)pool_argument; (void)object_init; (void)object_argument; (void)socket; (void)flags;
        real_creates++;
        return &real_pool;
}

static void count_pool_init(struct rte_mempool *pool, void *argument) {
        assert(pool == &fake_pool && argument == (void *)&pool_inits);
        pool_inits++;
}

static void count_object_init(struct rte_mempool *pool, void *argument, void *object, unsigned index) {
        assert(pool == &fake_pool && argument == (void *)&object_inits && object && index < pool->size);
        object_inits++;
}

int main(void) {
        uint8_t key[40] = {0};
        struct rte_eth_conf conf = {0};
        conf.rxmode.mq_mode = ETH_MQ_RX_RSS;
        conf.rx_adv_conf.rss_conf.rss_hf = ETH_RSS_IP;
        conf.rx_adv_conf.rss_conf.rss_key = key;
        assert(__wrap_rte_eth_dev_configure(0, 1, 1, &conf) == 0);
        assert(observed.rxmode.mq_mode == ETH_MQ_RX_NONE);
        assert(observed.rx_adv_conf.rss_conf.rss_hf == 0);
        assert(observed.rx_adv_conf.rss_conf.rss_key == NULL);
        assert(conf.rxmode.mq_mode == ETH_MQ_RX_RSS && conf.rx_adv_conf.rss_conf.rss_key == key);
        assert(__wrap_rte_eth_dev_configure(0, 2, 1, &conf) == -EINVAL && configured == 1);
        /* Pristine ONVM's checksum offload request is masked to the AF_XDP PMD's
         * capabilities at port and queue setup; the caller's structures are untouched. */
        conf.rxmode.offloads = DEV_RX_OFFLOAD_CHECKSUM;
        conf.txmode.offloads = DEV_TX_OFFLOAD_IPV4_CKSUM | DEV_TX_OFFLOAD_UDP_CKSUM | DEV_TX_OFFLOAD_TCP_CKSUM;
        assert(__wrap_rte_eth_dev_configure(0, 1, 1, &conf) == 0);
        assert(observed.rxmode.offloads == 0 && observed.txmode.offloads == 0);
        assert(conf.rxmode.offloads == DEV_RX_OFFLOAD_CHECKSUM);
        struct rte_eth_rxconf rxq = {.offloads = DEV_RX_OFFLOAD_CHECKSUM};
        struct rte_eth_txconf txq = {.offloads = DEV_TX_OFFLOAD_TCP_CKSUM | DEV_TX_OFFLOAD_MBUF_FAST_FREE};
        assert(__wrap_rte_eth_rx_queue_setup(0, 0, 8192, 3, &rxq, NULL) == 0 && observed_rxq.offloads == 0);
        assert(__wrap_rte_eth_tx_queue_setup(0, 0, 8192, 3, &txq) == 0 && observed_txq.offloads == 0);
        assert(rxq.offloads == DEV_RX_OFFLOAD_CHECKSUM);
        rx_capa = DEV_RX_OFFLOAD_IPV4_CKSUM;
        tx_capa = DEV_TX_OFFLOAD_MBUF_FAST_FREE;
        assert(__wrap_rte_eth_dev_configure(0, 1, 1, &conf) == 0);
        assert(observed.rxmode.offloads == DEV_RX_OFFLOAD_IPV4_CKSUM && observed.txmode.offloads == 0);
        assert(__wrap_rte_eth_tx_queue_setup(0, 0, 8192, 3, &txq) == 0 &&
               observed_txq.offloads == DEV_TX_OFFLOAD_MBUF_FAST_FREE);
        rx_capa = tx_capa = 0;
        driver = "net_mlx5";
        assert(__wrap_rte_eth_rx_queue_setup(0, 0, 8192, 3, &rxq, NULL) == 0 &&
               observed_rxq.offloads == DEV_RX_OFFLOAD_CHECKSUM);
        assert(__wrap_rte_eth_tx_queue_setup(0, 0, 8192, 3, &txq) == 0 && observed_txq.offloads == txq.offloads);
        assert(__wrap_rte_eth_dev_configure(0, 1, 1, &conf) == 0);
        assert(observed.rxmode.offloads == DEV_RX_OFFLOAD_CHECKSUM);
        assert(observed.rx_adv_conf.rss_conf.rss_key_len == 40);
        assert(observed.rxmode.mq_mode == ETH_MQ_RX_RSS);

        uint16_t rx = 1, tx = 1;
        assert(__wrap_rte_eth_dev_adjust_nb_rx_tx_desc(0, &rx, &tx) == 0 && rx == 8192 && tx == 8192);
        adjusted_rx = 2048;
        assert(__wrap_rte_eth_dev_adjust_nb_rx_tx_desc(0, &rx, &tx) == 0);
        adjusted_rx = 1024;
        assert(__wrap_rte_eth_dev_adjust_nb_rx_tx_desc(0, &rx, &tx) == -EOPNOTSUPP);

        struct xsk_socket_config xsk_conf = {.bind_flags = XDP_COPY | XDP_USE_NEED_WAKEUP};
        struct xsk_socket *socket = NULL;
        assert(__wrap_xsk_socket__create(&socket, "unused", 1, NULL, NULL, NULL, &xsk_conf) == -EINVAL);
        assert(__wrap_xsk_socket__create(&socket, "unused", 0, NULL, NULL, NULL, &xsk_conf) == 0);
        assert(observed_socket.bind_flags & XDP_ZEROCOPY);
        assert(!(observed_socket.bind_flags & XDP_COPY));
        assert(observed_socket.bind_flags & XDP_USE_NEED_WAKEUP);
        assert(xsk_conf.bind_flags & XDP_COPY);
        __wrap_xsk_socket__delete(socket);
        assert(deleted == 1);
        zero_copy = false;
        assert(__wrap_xsk_socket__create(&socket, "unused", 0, NULL, NULL, NULL, &xsk_conf) == -EOPNOTSUPP);
        assert(socket == NULL && deleted == 2);
        create_result = -EBUSY;
        assert(__wrap_xsk_socket__create(&socket, "unused", 0, NULL, NULL, NULL, &xsk_conf) == -EBUSY);
        assert(deleted == 2);
        /* The packet pool gets one page-aligned 4 KiB object per page on AF_XDP;
         * the stock ONVM request is 2048 + mbuf + headroom (2368-byte objects). */
        driver = "net_af_xdp";
        unsigned stock_element = 2048 + (unsigned)sizeof(struct rte_mbuf) + RTE_PKTMBUF_HEADROOM;
        struct rte_mempool *pool = __wrap_rte_mempool_create("MProc_pktmbuf_pool", 3, stock_element, 512,
                                                             0, count_pool_init, &pool_inits,
                                                             count_object_init, &object_inits, 3, 0);
        assert(pool == &fake_pool && real_creates == 0);
        assert(64 + pool->elt_size == 4096 && pool->elt_size >= stock_element);
        assert(observed_pool_flags & MEMPOOL_F_NO_SPREAD);
        assert(strcmp(observed_operations, "ring_mp_mc") == 0);
        assert(strcmp(observed_zone_name, "MProc_pktmbuf_pool_pg") == 0 && observed_zone_align == 4096);
        assert(observed_page_size == 4096 && fake_zone.len == 3 * 4096 && pool->populated_size == 3);
        assert(pool_inits == 1 && object_inits == 3);
        rte_mempool_free(pool);
        assert(zone_frees == 1 && pool_frees == 1);
        /* Other pools, and every pool on non-AF_XDP ports, use stock creation. */
        assert(__wrap_rte_mempool_create("MProc_nf_msg_mempool", 3, 64, 8, 0, NULL, NULL, NULL, NULL, 3, 0)
               == &real_pool && real_creates == 1);
        driver = "net_mlx5";
        assert(__wrap_rte_mempool_create("MProc_pktmbuf_pool", 3, stock_element, 512, 0, NULL, NULL,
                                          NULL, NULL, 3, 0) == &real_pool && real_creates == 2);
        puts("AF_XDP PMD initialization adapter tests: PASS");
        return 0;
}
