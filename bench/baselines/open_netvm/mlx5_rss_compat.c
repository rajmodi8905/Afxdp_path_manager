/* SPDX-License-Identifier: BSD-3-Clause
 * Initialization-only compatibility for OpenNetVM v20.10 + DPDK v20.05 mlx5.
 * OpenNetVM supplies a 40-byte key but leaves rss_key_len at zero. */
#include <stdint.h>

#include <rte_ethdev.h>

#define MLX5_RSS_KEY_LENGTH 40u

int __real_rte_eth_dev_configure(uint16_t port_id, uint16_t nb_rx_q,
                                 uint16_t nb_tx_q,
                                 const struct rte_eth_conf *eth_conf);

int
__wrap_rte_eth_dev_configure(uint16_t port_id, uint16_t nb_rx_q,
                             uint16_t nb_tx_q,
                             const struct rte_eth_conf *eth_conf) {
        struct rte_eth_conf compatible;

        if (eth_conf == NULL || eth_conf->rx_adv_conf.rss_conf.rss_key == NULL ||
            eth_conf->rx_adv_conf.rss_conf.rss_key_len != 0)
                return __real_rte_eth_dev_configure(port_id, nb_rx_q, nb_tx_q,
                                                    eth_conf);
        compatible = *eth_conf;
        compatible.rx_adv_conf.rss_conf.rss_key_len = MLX5_RSS_KEY_LENGTH;
        return __real_rte_eth_dev_configure(port_id, nb_rx_q, nb_tx_q,
                                            &compatible);
}
