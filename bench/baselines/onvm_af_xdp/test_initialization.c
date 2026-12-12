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
#include <rte_ethdev.h>

int __wrap_rte_eth_dev_configure(uint16_t, uint16_t, uint16_t, const struct rte_eth_conf *);
int __wrap_rte_eth_dev_adjust_nb_rx_tx_desc(uint16_t, uint16_t *, uint16_t *);
int __wrap_xsk_socket__create(struct xsk_socket **, const char *, __u32, struct xsk_umem *,
                             struct xsk_ring_cons *, struct xsk_ring_prod *, const struct xsk_socket_config *);
void __wrap_xsk_socket__delete(struct xsk_socket *);
int __wrap_rte_eth_rx_queue_setup(uint16_t, uint16_t, uint16_t, unsigned int,
                                  const struct rte_eth_rxconf *, struct rte_mempool *);
int __wrap_rte_eth_tx_queue_setup(uint16_t, uint16_t, uint16_t, unsigned int,
                                  const struct rte_eth_txconf *);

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
        puts("AF_XDP PMD initialization adapter tests: PASS");
        return 0;
}
