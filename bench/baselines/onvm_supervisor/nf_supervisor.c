/* SPDX-License-Identifier: BSD-3-Clause */
/*
 * A liveness check for one NF of the stock OpenNetVM manager.
 *
 * The stock manager cleans up after an NF when the NF itself sends
 * MSG_NF_STOPPING, which an NF killed with SIGKILL cannot do. This secondary
 * process waits for the exit of the NF's process and then sends that message
 * in its place, so the unchanged manager runs its own cleanup. In observe mode
 * it only reports the exit.
 *
 *   nf_supervisor EAL_ARGS -- act|observe INSTANCE PID
 *
 * It also reports the packet pool's occupancy ten times a second, so that
 * buffers lost by a failure are visible. It uses an lcore of its own, because a
 * mempool keeps one cache per lcore.
 */
#include <errno.h>
#include <inttypes.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

#include <rte_eal.h>
#include <rte_mempool.h>
#include <rte_memzone.h>
#include <rte_ring.h>

#include "onvm_common.h"

#ifndef SYS_pidfd_open
#define SYS_pidfd_open 434
#endif

static volatile sig_atomic_t running = 1;

static void
stop(int signum) {
        (void)signum;
        running = 0;
}

static uint64_t
realtime_ns(void) {
        struct timespec now;

        clock_gettime(CLOCK_REALTIME, &now);
        return (uint64_t)now.tv_sec * 1000000000u + (uint64_t)now.tv_nsec;
}

/* What onvm_nflib_cleanup() sends when an NF stops on request. */
static int
send_stop(struct onvm_nf *nf, struct rte_mempool *messages, struct rte_ring *manager) {
        struct onvm_nf_msg *message;

        if (rte_mempool_get(messages, (void **)&message) != 0)
                return -1;
        message->msg_type = MSG_NF_STOPPING;
        message->msg_data = nf;
        if (rte_ring_enqueue(manager, message) < 0) {
                rte_mempool_put(messages, message);
                return -1;
        }
        return 0;
}

int
main(int argc, char *argv[]) {
        const struct rte_memzone *zone;
        struct rte_mempool *packets, *messages;
        struct rte_ring *manager;
        struct onvm_nf *nfs;
        struct pollfd process;
        unsigned long instance;
        char *end = NULL;
        long pid;
        int act, sent, used = rte_eal_init(argc, argv);

        if (used < 0)
                return EXIT_FAILURE;
        argc -= used;
        argv += used;
        if (argc != 4 || (strcmp(argv[1], "act") != 0 && strcmp(argv[1], "observe") != 0))
                goto usage;
        act = strcmp(argv[1], "act") == 0;
        instance = strtoul(argv[2], &end, 10);
        if (*end || instance == 0 || instance >= MAX_NFS)
                goto usage;
        pid = strtol(argv[3], &end, 10);
        if (*end || pid <= 1)
                goto usage;

        zone = rte_memzone_lookup(MZ_NF_INFO);
        packets = rte_mempool_lookup(PKTMBUF_POOL_NAME);
        messages = rte_mempool_lookup(_NF_MSG_POOL_NAME);
        manager = rte_ring_lookup(_MGR_MSG_QUEUE_NAME);
        if (!zone || !packets || !messages || !manager) {
                fprintf(stderr, "the OpenNetVM manager's shared state is missing\n");
                return EXIT_FAILURE;
        }
        nfs = zone->addr;
        /* A descriptor cannot refer to a later process with the same ID, and
         * it becomes readable at exit even while the process is a zombie. */
        process.fd = (int)syscall(SYS_pidfd_open, (pid_t)pid, 0);
        process.events = POLLIN;
        if (process.fd < 0 || nfs[instance].status != NF_RUNNING) {
                fprintf(stderr, "instance %lu is not running as process %ld\n", instance, pid);
                return EXIT_FAILURE;
        }
        signal(SIGINT, stop);
        signal(SIGTERM, stop);
        printf("{\"nf_supervisor\":\"ready\",\"act\":%s,\"instance\":%lu,\"pid\":%ld,\"pool_size\":%u,\"realtime_ns\":%" PRIu64 "}\n",
               act ? "true" : "false", instance, pid, packets->size, realtime_ns());
        fflush(stdout);
        while (running) {
                if (process.fd < 0) {
                        poll(NULL, 0, 100);
                } else if (poll(&process, 1, 100) > 0) {
                        printf("{\"nf_supervisor\":\"exit\",\"instance\":%lu,\"realtime_ns\":%" PRIu64 "}\n",
                               instance, realtime_ns());
                        close(process.fd);
                        process.fd = -1;
                        if (act) {
                                sent = send_stop(&nfs[instance], messages, manager) == 0;
                                printf("{\"nf_supervisor\":\"stop_sent\",\"ok\":%s,\"realtime_ns\":%" PRIu64 "}\n",
                                       sent ? "true" : "false", realtime_ns());
                        }
                }
                printf("{\"nf_supervisor\":\"pool\",\"in_use\":%u,\"status\":%u,\"realtime_ns\":%" PRIu64 "}\n",
                       rte_mempool_in_use_count(packets), (unsigned)nfs[instance].status, realtime_ns());
                fflush(stdout);
        }
        return EXIT_SUCCESS;

usage:
        fprintf(stderr, "usage: nf_supervisor EAL_ARGS -- act|observe INSTANCE PID\n");
        return EXIT_FAILURE;
}
