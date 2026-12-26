/* SPDX-License-Identifier: BSD-3-Clause */
#include <arpa/inet.h>
#include <errno.h>
#include <getopt.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#include <rte_eal.h>
#include <rte_ether.h>
#include <rte_kni.h>
#include <rte_mbuf.h>

#define KNI_NAME "amma_kni0"
#define FRAME_LENGTH 60
#define WAIT_ITERATIONS 30000

static volatile sig_atomic_t force_stop;

static void
handle_signal(int signal_number) {
        (void)signal_number;
        force_stop = 1;
}

static int
config_network_if(uint16_t port_id, uint8_t if_up) {
        (void)port_id;
        (void)if_up;
        return 0;
}

static int
wait_for_file(struct rte_kni *kni, const char *path) {
        for (unsigned i = 0; i < WAIT_ITERATIONS && !force_stop; i++) {
                (void)rte_kni_handle_request(kni);
                if (access(path, F_OK) == 0)
                        return 0;
                usleep(1000);
        }
        return -ETIMEDOUT;
}

static struct rte_mbuf *
make_packet(struct rte_mempool *pool) {
        static const struct rte_ether_addr destination = {
                .addr_bytes = {0x02, 0x41, 0x4d, 0x4d, 0x41, 0x01},
        };
        static const struct rte_ether_addr source = {
                .addr_bytes = {0x02, 0x41, 0x4d, 0x4d, 0x41, 0x02},
        };
        static const char marker[] = "AMMA-KNI-USERSPACE-TO-KERNEL";
        struct rte_ether_hdr *ether;
        struct rte_mbuf *mbuf;
        uint8_t *data;

        mbuf = rte_pktmbuf_alloc(pool);
        if (!mbuf)
                return NULL;
        data = (uint8_t *)(void *)rte_pktmbuf_append(mbuf, FRAME_LENGTH);
        if (!data) {
                rte_pktmbuf_free(mbuf);
                return NULL;
        }
        memset(data, 0, FRAME_LENGTH);
        ether = (struct rte_ether_hdr *)(void *)data;
        rte_ether_addr_copy(&destination, &ether->d_addr);
        rte_ether_addr_copy(&source, &ether->s_addr);
        ether->ether_type = htons(0x88b5);
        memcpy(data + sizeof(*ether), marker, sizeof(marker) - 1);
        return mbuf;
}

int
main(int argc, char **argv) {
        static const struct option options[] = {
                {"trigger-file", required_argument, NULL, 't'},
                {"stop-file", required_argument, NULL, 's'},
                {NULL, 0, NULL, 0},
        };
        const char *trigger_file = NULL;
        const char *stop_file = NULL;
        struct rte_mempool *pool = NULL;
        struct rte_kni *kni = NULL;
        struct rte_kni_conf conf;
        struct rte_kni_ops ops;
        struct rte_mbuf *mbuf;
        int eal_args;
        int option;
        int status = 1;

        signal(SIGINT, handle_signal);
        signal(SIGTERM, handle_signal);
        eal_args = rte_eal_init(argc, argv);
        if (eal_args < 0)
                return 1;
        argc -= eal_args;
        argv += eal_args;
        optind = 1;
        while ((option = getopt_long(argc, argv, "t:s:", options, NULL)) != -1) {
                if (option == 't')
                        trigger_file = optarg;
                else if (option == 's')
                        stop_file = optarg;
                else
                        goto out;
        }
        if (!trigger_file || !stop_file) {
                fprintf(stderr, "--trigger-file and --stop-file are required\n");
                goto out;
        }

        pool = rte_pktmbuf_pool_create(
                "KNI_SMOKE_POOL", 2048, 0, 0,
                RTE_MBUF_DEFAULT_BUF_SIZE, rte_socket_id());
        if (!pool) {
                fprintf(stderr, "cannot create KNI mbuf pool\n");
                goto out;
        }
        if (rte_kni_init(1) != 0) {
                fprintf(stderr, "cannot initialize KNI subsystem\n");
                goto out;
        }

        memset(&conf, 0, sizeof(conf));
        snprintf(conf.name, sizeof(conf.name), "%s", KNI_NAME);
        conf.group_id = 0;
        conf.mbuf_size = RTE_MBUF_DEFAULT_BUF_SIZE;
        conf.mtu = 1500;
        conf.min_mtu = 68;
        conf.max_mtu = 1500;
        conf.mac_addr[0] = 0x02;
        conf.mac_addr[1] = 0x41;
        conf.mac_addr[2] = 0x4d;
        conf.mac_addr[3] = 0x4d;
        conf.mac_addr[4] = 0x41;
        conf.mac_addr[5] = 0x01;

        memset(&ops, 0, sizeof(ops));
        ops.port_id = UINT16_MAX;
        ops.config_network_if = config_network_if;
        kni = rte_kni_alloc(pool, &conf, &ops);
        if (!kni) {
                fprintf(stderr, "cannot allocate KNI interface\n");
                goto out;
        }

        printf("{\"kni_ready\":true,\"interface\":\"%s\","
               "\"iova_mode\":\"%s\"}\n",
               KNI_NAME,
               rte_eal_iova_mode() == RTE_IOVA_VA ? "va" : "pa");
        fflush(stdout);
        if (wait_for_file(kni, trigger_file) != 0) {
                fprintf(stderr, "timed out waiting for trigger\n");
                goto out;
        }

        mbuf = make_packet(pool);
        if (!mbuf) {
                fprintf(stderr, "cannot allocate controlled packet\n");
                goto out;
        }
        if (rte_kni_tx_burst(kni, &mbuf, 1) != 1) {
                rte_pktmbuf_free(mbuf);
                fprintf(stderr, "KNI userspace-to-kernel enqueue failed\n");
                goto out;
        }
        printf("{\"userspace_to_kernel_packets\":1,"
               "\"frame_length\":%u,\"ether_type\":\"0x88b5\"}\n",
               FRAME_LENGTH);
        fflush(stdout);

        if (wait_for_file(kni, stop_file) != 0 && !force_stop) {
                fprintf(stderr, "timed out waiting for stop\n");
                goto out;
        }
        status = 0;

out:
        if (kni)
                (void)rte_kni_release(kni);
        rte_kni_close();
        (void)rte_eal_cleanup();
        return status;
}
