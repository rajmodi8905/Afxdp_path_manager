/*
 * E5 harness (test build only, never part of the manager):
 * linked into a throwaway copy of the combined manager with
 * -Wl,--wrap=rte_pktmbuf_pool_create. The ONVM packet pool
 * (PKTMBUF_POOL_NAME) becomes a pinned-external-buffer pool whose 4 KiB data
 * buffers live in a DPDK memzone, i.e. exactly the kind of mbuf the zero-copy
 * design hands to NFs. Everything else (manager, nflib, simple_forward,
 * bridge) is stock. This tests that the real NF stack runs on such mbufs.
 */
#include <stdio.h>
#include <string.h>
#include <rte_errno.h>
#include <rte_mbuf.h>
#include <rte_memzone.h>
#include "onvm_common.h"

struct rte_mempool *__real_rte_pktmbuf_pool_create(const char *name, unsigned int n, unsigned int cache_size,
                                                   uint16_t priv_size, uint16_t data_room_size, int socket_id);

struct rte_mempool *__wrap_rte_pktmbuf_pool_create(const char *name, unsigned int n, unsigned int cache_size,
                                                   uint16_t priv_size, uint16_t data_room_size, int socket_id);
struct rte_mempool *__wrap_rte_pktmbuf_pool_create(const char *name, unsigned int n, unsigned int cache_size,
                                                   uint16_t priv_size, uint16_t data_room_size, int socket_id) {
        const struct rte_memzone *mz;
        struct rte_pktmbuf_extmem ext;
        struct rte_mempool *mp;
        size_t len = (size_t)n * 4096u;

        if (strcmp(name, PKTMBUF_POOL_NAME) != 0)
                return __real_rte_pktmbuf_pool_create(name, n, cache_size, priv_size, data_room_size, socket_id);
        mz = rte_memzone_reserve_aligned("zc_wrap_frames", len, socket_id, RTE_MEMZONE_2MB, 2u << 20);
        if (!mz) {
                fprintf(stderr, "ZC-WRAP: frame memzone (%zu MiB): %s\n", len >> 20, rte_strerror(rte_errno));
                return NULL;
        }
        ext = (struct rte_pktmbuf_extmem){ .buf_ptr = mz->addr, .buf_iova = RTE_BAD_IOVA, .buf_len = len,
                                           .elt_size = 4096 };
        mp = rte_pktmbuf_pool_create_extbuf(name, n, cache_size, priv_size, 4096, socket_id, &ext, 1);
        fprintf(stderr, "ZC-WRAP: %s is a PINNED-EXTBUF pool: %u mbufs over memzone %p (%zu MiB), cache %u: %s\n",
                name, n, mz->addr, len >> 20, cache_size, mp ? "ok" : rte_strerror(rte_errno));
        return mp;
}
