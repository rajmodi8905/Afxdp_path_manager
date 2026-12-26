/*********************************************************************
 *                     openNetVM
 *              https://sdnfv.github.io
 *
 *   BSD LICENSE
 *
 *   Copyright(c)
 *            2015-2019 George Washington University
 *            2015-2019 University of California Riverside
 *   All rights reserved.
 *
 *   Redistribution and use in source and binary forms, with or without
 *   modification, are permitted provided that the following conditions
 *   are met:
 *
 *     * Redistributions of source code must retain the above copyright
 *       notice, this list of conditions and the following disclaimer.
 *     * Redistributions in binary form must reproduce the above copyright
 *       notice, this list of conditions and the following disclaimer in
 *       the documentation and/or other materials provided with the
 *       distribution.
 *     * The name of the author may not be used to endorse or promote
 *       products derived from this software without specific prior
 *       written permission.
 *
 *   THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
 *   "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
 *   LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
 *   A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
 *   OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
 *   SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
 *   LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
 *   DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
 *   THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
 *   (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
 *   OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
 *
 ********************************************************************/

/******************************************************************************

                            onvm_afxdp_types.h

    Data structures for the AF_XDP datapath. Includes UMEM management,
    XSK socket state, per-socket statistics, and runtime configuration.

******************************************************************************/

#ifndef _ONVM_AFXDP_TYPES_H_
#define _ONVM_AFXDP_TYPES_H_

/********************************System Headers*******************************/

#include <stdint.h>
#include <stdbool.h>
#include <assert.h>
#include <errno.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <locale.h>
#include <getopt.h>

#include <sys/resource.h>
#include <arpa/inet.h>
#include <net/if.h>
#include <linux/if_link.h>
#include <linux/if_ether.h>
#include <netinet/ip.h>
#include <netinet/udp.h>
#include <netinet/tcp.h>

/*****************************AF_XDP / BPF Headers****************************/

#include <bpf/bpf.h>
#include <xdp/xsk.h>
#include <xdp/libxdp.h>

/*****************************Internal Headers********************************/

#include "onvm_afxdp_config.h"
#include "onvm_afxdp_demand.h"   /* no-op unless -DAFXDP_PROFILE_DEMAND */

/**************************** UMEM Info ***************************************/

/*
 * Manages the shared UMEM (Unified Memory) region.
 *
 * UMEM is the packet buffer pool shared between kernel and userspace.
 * The kernel writes received packets into UMEM frames; userspace reads
 * them from the RX ring. For TX, userspace writes packets into UMEM
 * and the kernel reads them from the TX ring.
 *
 * The Fill Ring (fq) and Completion Ring (cq) manage buffer ownership:
 *   - Fill Ring:       userspace → kernel  ("here are empty frames to fill")
 *   - Completion Ring: kernel → userspace  ("these TX frames are done, reuse them")
 */
struct afxdp_umem_info {
        struct xsk_ring_prod fq;      /* Fill ring (producer: userspace) */
        struct xsk_ring_cons cq;      /* Completion ring (consumer: userspace) */
        struct xsk_umem *umem;        /* libxdp UMEM handle */
        void *buffer;                 /* Raw pointer to the mmap'd UMEM region */
};

/**************************** Socket Stats ************************************/

/*
 * Per-socket packet statistics, sampled periodically by the stats thread.
 */
struct afxdp_stats_record {
        uint64_t timestamp;           /* Timestamp of this measurement (ns) */
        uint64_t rx_packets;          /* Total RX packets received */
        uint64_t rx_bytes;            /* Total RX bytes received */
        uint64_t tx_packets;          /* Total TX packets transmitted */
        uint64_t tx_bytes;            /* Total TX bytes transmitted */
        uint64_t rx_dropped;          /* Packets dropped on RX (no free UMEM frame / ring full) */
        uint64_t tx_dropped;          /* Packets dropped on TX (XSK TX ring full) */
        uint64_t fill_submitted;       /* Frames submitted to the Fill ring */
        uint64_t tx_completions;       /* Frames reclaimed from Completion ring */
        uint64_t fill_exhausted;
        uint64_t allocator_exhausted;
        uint64_t holder_exhausted;
        uint64_t mbuf_exhausted;
        uint64_t invalid_frame_returns;
        uint64_t duplicate_frame_returns;
        uint64_t wrong_slice_returns;
        uint64_t illegal_frame_transitions;
        uint64_t copy_rx_packets;
        uint64_t copy_rx_bytes;
        uint64_t copy_rx_failures;
        uint64_t copy_tx_packets;
        uint64_t copy_tx_bytes;
        uint64_t copy_tx_failures;
        /* Zero copy: packets that crossed between the AF_XDP and ONVM
         * representations as their own UMEM frame (no payload copy), and
         * mbufs refused at a boundary because they cannot be represented
         * as one UMEM frame (multi-segment, cloned, foreign pool, ...). */
        uint64_t zc_rx_packets;
        uint64_t zc_tx_packets;
        uint64_t unsupported_mbuf;
};

/* Datapath counters have multiple writers/readers. Relaxed atomics preserve
 * exact totals without adding ordering to packet ownership, while snapshots
 * prevent the reporting thread from racing ordinary C loads. */
#define AFXDP_COUNTER_ADD(object, field, value) \
        __atomic_fetch_add(&(object)->field, (uint64_t)(value), __ATOMIC_RELAXED)
#define AFXDP_COUNTER_INC(object, field) AFXDP_COUNTER_ADD(object, field, 1)
#define AFXDP_COUNTER_LOAD(object, field) \
        __atomic_load_n(&(object)->field, __ATOMIC_RELAXED)

static inline void
afxdp_counter_update_max(uint64_t *counter, uint64_t value) {
        uint64_t current = __atomic_load_n(counter, __ATOMIC_RELAXED);
        while (current < value &&
               !__atomic_compare_exchange_n(counter, &current, value, false,
                                            __ATOMIC_RELAXED,
                                            __ATOMIC_RELAXED)) {
        }
}

static inline void
afxdp_stats_snapshot(const struct afxdp_stats_record *source,
                     struct afxdp_stats_record *snapshot) {
#define AFXDP_SNAPSHOT_FIELD(field) \
        snapshot->field = AFXDP_COUNTER_LOAD(source, field)
        AFXDP_SNAPSHOT_FIELD(timestamp);
        AFXDP_SNAPSHOT_FIELD(rx_packets);
        AFXDP_SNAPSHOT_FIELD(rx_bytes);
        AFXDP_SNAPSHOT_FIELD(tx_packets);
        AFXDP_SNAPSHOT_FIELD(tx_bytes);
        AFXDP_SNAPSHOT_FIELD(rx_dropped);
        AFXDP_SNAPSHOT_FIELD(tx_dropped);
        AFXDP_SNAPSHOT_FIELD(fill_submitted);
        AFXDP_SNAPSHOT_FIELD(tx_completions);
        AFXDP_SNAPSHOT_FIELD(fill_exhausted);
        AFXDP_SNAPSHOT_FIELD(allocator_exhausted);
        AFXDP_SNAPSHOT_FIELD(holder_exhausted);
        AFXDP_SNAPSHOT_FIELD(mbuf_exhausted);
        AFXDP_SNAPSHOT_FIELD(invalid_frame_returns);
        AFXDP_SNAPSHOT_FIELD(duplicate_frame_returns);
        AFXDP_SNAPSHOT_FIELD(wrong_slice_returns);
        AFXDP_SNAPSHOT_FIELD(illegal_frame_transitions);
        AFXDP_SNAPSHOT_FIELD(copy_rx_packets);
        AFXDP_SNAPSHOT_FIELD(copy_rx_bytes);
        AFXDP_SNAPSHOT_FIELD(copy_rx_failures);
        AFXDP_SNAPSHOT_FIELD(copy_tx_packets);
        AFXDP_SNAPSHOT_FIELD(copy_tx_bytes);
        AFXDP_SNAPSHOT_FIELD(copy_tx_failures);
        AFXDP_SNAPSHOT_FIELD(zc_rx_packets);
        AFXDP_SNAPSHOT_FIELD(zc_tx_packets);
        AFXDP_SNAPSHOT_FIELD(unsupported_mbuf);
#undef AFXDP_SNAPSHOT_FIELD
}

/**************************** XSK Socket Info *********************************/

/*
 * Complete state for a single AF_XDP socket.
 *
 * Each socket is bound to one (interface, queue_id) pair and manages
 * its own RX/TX descriptor rings plus a pool of UMEM frame addresses.
 *
 * Ring layout:
 *   RX ring (consumer): kernel places received packet descriptors here
 *   TX ring (producer): userspace places outgoing packet descriptors here
 *
 * Frame allocator:
 *   umem_frame_addr[] is a simple stack-based free list of UMEM offsets.
 *   umem_frame_free tracks how many free frames remain.
 */
#ifdef AFXDP_PROFILE_INGRESS
struct afxdp_ingress_sock;
#endif
struct afxdp_socket_info {
        /* Descriptor rings */
        struct xsk_ring_cons rx;              /* RX ring (consumer) */
        struct xsk_ring_prod tx;              /* TX ring (producer) */

        /* Back-reference to the shared UMEM */
        struct afxdp_umem_info *umem;

        /* Per-socket Fill/Completion rings for shared-UMEM sockets.
         * For the first socket (Socket 0), these are unused — it uses
         * umem->fq / umem->cq that were set up by xsk_umem__create().
         * For subsequent shared sockets (Socket 1+), xsk_socket__create_shared()
         * sets up independent rings here so each port has isolated DMA
         * buffer management.  Use the AFXDP_XSK_FQ / AFXDP_XSK_CQ macros
         * to get the correct ring for a given socket. */
        struct xsk_ring_prod own_fq;
        struct xsk_ring_cons own_cq;
        bool has_own_rings;    /* true when own_fq/own_cq are active */

        /* libxdp socket handle */
        struct xsk_socket *xsk;

        /* UMEM frame free-list.
         * In multi-threaded chain mode, we use an rte_ring (MPSC) so that
         * the TX thread, NF threads, and RX thread can all push/pop
         * frames without data races.  The rte_ring stores uint64_t
         * addresses cast to (void *). */
        uint64_t umem_frame_addr[AFXDP_NUM_FRAMES]; /* init-time bootstrap only */
        uint32_t umem_frame_free;                    /* init-time bootstrap only */
        void *umem_frame_ring;                       /* struct rte_ring * (MPSC) */

        /* Zero-copy frame allocator (combined mode). When set, it replaces
         * umem_frame_ring: a pinned-external-buffer mbuf pool whose buffers
         * are exactly this slice's UMEM frames, one permanent mbuf per frame.
         * frame_mbuf[i] is the mbuf of frame slice_start + i. NFs that free an
         * mbuf return the frame to this allocator through the pool. */
        void *frame_pool;                            /* struct rte_mempool * */
        void **frame_mbuf;                           /* struct rte_mbuf *[] */
        /* The other slice's socket. Frames cross sockets in zero-copy mode
         * (A2O frames leave on Port 1, O2A frames on Port 0); ownership,
         * validation and frees are routed to the frame's home socket. */
        struct afxdp_socket_info *peer;

        /* Immutable ownership bounds for this socket's static UMEM slice. */
        uint32_t slice_start;
        uint32_t slice_frame_count;
        uint64_t slice_byte_start;
        uint64_t slice_byte_end;
        const char *role_name;

#ifdef AFXDP_VALIDATION
        struct afxdp_frame_validation {
                uint8_t state;
                uint8_t last_free_state;
                uint16_t reserved;
                uint32_t last_free_tid;
        } *frame_validation;
#endif

        /* Outstanding TX descriptors not yet completed by the kernel */
        uint32_t outstanding_tx;
        /* RX descriptors consumed but not yet replaced on the Fill ring.
         * Only the RX thread reads or writes this value. */
        uint32_t fill_refill_debt;
        bool zero_copy_active;

#ifdef AFXDP_PROFILE_INGRESS
        /* Ingress instrumentation of this socket, NULL until the profiler
         * attaches (onvm_afxdp_ingress_prof.h). Absent in release builds. */
        struct afxdp_ingress_sock *iprof;
#endif

        /* Live statistics (updated inline during packet processing) */
        struct afxdp_stats_record stats;

        /* Previous stats snapshot (for rate calculations) */
        struct afxdp_stats_record prev_stats;
};

/*
 * Convenience macros: return the correct FQ / CQ pointer for a socket.
 * Socket 0 (first socket):  uses umem->fq / umem->cq
 * Socket 1+ (shared UMEM): uses own_fq / own_cq
 */
#define AFXDP_XSK_FQ(xsk) \
        ((xsk)->has_own_rings ? &(xsk)->own_fq : &(xsk)->umem->fq)
#define AFXDP_XSK_CQ(xsk) \
        ((xsk)->has_own_rings ? &(xsk)->own_cq : &(xsk)->umem->cq)

static inline bool
afxdp_frame_belongs_to_slice(const struct afxdp_socket_info *xsk,
                             uint64_t frame) {
        return (frame % AFXDP_FRAME_SIZE) == 0 &&
               frame < AFXDP_UMEM_TOTAL_BYTES &&
               frame >= xsk->slice_byte_start &&
               frame < xsk->slice_byte_end;
}

/* Ingress instrumentation hooks (no-op unless -DAFXDP_PROFILE_INGRESS);
 * they need the complete socket structure above. */
#include "onvm_afxdp_ingress_prof.h"

enum afxdp_frame_state {
        AFXDP_FRAME_FREE = 0,
        AFXDP_FRAME_ALLOCATED,
        AFXDP_FRAME_FILL,
        AFXDP_FRAME_RX,
        AFXDP_FRAME_NATIVE_NF,
        AFXDP_FRAME_IPC_A2O,
        AFXDP_FRAME_IPC_O2A,
        AFXDP_FRAME_MBUF_COPY_SOURCE,
        AFXDP_FRAME_TX,
        AFXDP_FRAME_COMPLETION,
        /* Zero copy: the frame travels as its own pinned mbuf (ONVM side).
         * An NF may free it with rte_pktmbuf_free, which puts it straight
         * back into the home pool, so the allocator also accepts this state. */
        AFXDP_FRAME_DPDK_OWNED,
};

enum crosschain_mode {
        CROSSCHAIN_MODE_OFF = 0,
        CROSSCHAIN_MODE_A2O,
        CROSSCHAIN_MODE_O2A,
        CROSSCHAIN_MODE_BIDIR,
};

/**************************** Runtime Config **********************************/

/*
 * Runtime configuration for the AF_XDP manager.
 * Populated from command-line arguments at startup.
 */
struct afxdp_config {
        uint64_t pkt_limit;                   /* Auto-shutdown after N packets (0=off) */

        char ifname[IF_NAMESIZE];             /* Interface name (e.g. "eth0") */
        char xdp_obj_file[512];               /* Path to compiled .o eBPF object */
        char xdp_prog_name[64];               /* Section/function name in the .o */

        enum xdp_attach_mode attach_mode;     /* Native, SKB (generic), or auto */
        __u32 xdp_flags;                      /* XDP flags for socket binding */
        uint32_t time_to_live;                /* Auto-shutdown after N seconds (0=off) */
        int ifindex;                          /* Interface index from if_nametoindex() */
        int xsk_if_queue;                     /* RX queue index to bind to */
        int stats_interval;                   /* Seconds between stats output */

        __u16 xsk_bind_flags;                 /* Copy-mode vs zero-copy flags */

        bool xsk_poll_mode;                   /* Use poll() instead of busy-wait */
        bool custom_xdp_prog;                 /* true if user supplied a custom .o */
        bool verbose;                         /* Enable verbose logging */

        /* NF chain specification (comma-separated NF type names, from -C flag) */
        char nf_chain_spec[512];
        bool use_real_nfs;                    /* true when -C is provided */

        /* Combined architecture: DPDK port (Port 1) configuration.
         * Only used when USE_COMBINED is defined (-D flag). */
        char dpdk_ifname[IF_NAMESIZE];        /* Port 1 interface name        */
        int  dpdk_ifindex;                    /* Port 1 interface index       */
        bool combined_mode;                   /* true when -D is provided     */
        bool bench_native_only;               /* explicitly disable ONVM side */
        bool bench_onvm_only;                 /* explicitly disable native side */
        bool onvm_diagnostic_wait;            /* do not launch/require NFs    */
        uint32_t onvm_readiness_timeout;       /* seconds                      */
        uint16_t onvm_chain_length;            /* supervised Port 1 NFs        */

        /* Environment-configured manager-side cross-chain handoff rules. */
        enum crosschain_mode crosschain_mode;
        bool crossing_copy;                    /* control: copy at crossing  */
        uint16_t a2o_after_native;
        uint16_t a2o_target_service;
        uint16_t o2a_after_service;
        uint16_t o2a_target_native;
};

/**************************** NF Chaining Types *******************************/

struct combined_onvm_control;
struct crosschain_ipc_ctx;

/*
 * Per-packet metadata carried through the NF chain.
 * The NF handler sets `action` to decide what happens next.
 */
struct afxdp_pkt_meta {
        uint8_t  action;          /* AFXDP_NF_ACTION_*                       */
        uint8_t  chain_index;     /* Current position in the chain           */
        uint16_t destination;     /* Target NF id (used with ACTION_TONF)    */
        uint32_t flags;           /* Reserved for future per-packet flags    */
};

/*
 * Descriptor linking a packet to its UMEM location.
 * This is what the ring payload ultimately refers to.
 */
struct afxdp_nf_desc {
        uint64_t umem_addr;       /* UMEM offset of the frame                */
        uint32_t len;             /* Packet length in bytes                  */
        uint32_t _pad;            /* Alignment padding                       */
};

/*
 * Packet holder — the object placed inside NF rings.
 * Combines the UMEM descriptor with NF routing metadata.
 */
struct afxdp_pkt_holder {
        struct afxdp_nf_desc  desc;    /* UMEM address + frame length        */
        struct afxdp_pkt_meta meta;    /* NF action / state metadata         */
};

/*
 * Per-NF statistics counters.
 */
struct afxdp_nf_stats {
        uint64_t rx_packets;      /* Packets dequeued from NF RX ring        */
        uint64_t tx_packets;      /* Packets routed from this NF             */
        uint64_t rx_bytes;        /* Total bytes received by this NF         */
        uint64_t tx_bytes;        /* Total bytes routed from this NF         */
        uint64_t dropped;         /* Packets dropped by this NF              */
        uint64_t benchmark_packets; /* Reserved benchmark frames processed     */
        uint64_t benchmark_hop_failures; /* Invalid benchmark hop increments      */
        uint64_t rx_ring_full;    /* Failed enqueues into this NF's RX ring  */
        uint64_t tx_ring_full;    /* Failed enqueues into this NF's TX ring  */
        uint64_t rx_ring_high_water;
        uint64_t tx_ring_high_water;
        uint64_t rx_bursts;       /* Non-empty NF RX dequeues              */
        uint64_t tx_bursts;       /* Non-empty manager NF-TX dequeues      */
};

/*
 * NF handler callback type.
 * Called for each packet dequeued from the NF's RX ring.
 * The handler inspects/modifies the packet and sets meta.action.
 * Returns 0 on success, negative errno on error.
 */
struct afxdp_nf;  /* forward declaration */
typedef int (*afxdp_nf_handler_fn)(struct afxdp_pkt_holder *pkt,
                                   struct afxdp_nf *nf);

/* Setup: called once when the NF thread starts (optional). */
typedef int (*afxdp_nf_setup_fn)(struct afxdp_nf *nf);

/* Teardown: called once when the NF thread exits (optional). */
typedef void (*afxdp_nf_teardown_fn)(struct afxdp_nf *nf);

/*
 * NF function table — groups all callbacks for an NF type.
 */
struct afxdp_nf_function_table {
        afxdp_nf_handler_fn   pkt_handler;    /* required */
        afxdp_nf_setup_fn     setup;          /* optional, NULL = noop */
        afxdp_nf_teardown_fn  teardown;       /* optional, NULL = noop */
};

/*
 * NF instance — represents one network function in the chain.
 */
struct afxdp_nf {
        uint16_t nf_id;                           /* Unique NF identifier    */
        uint16_t chain_position;                  /* Position in chain (0-based) */

        /* DPDK SPSC packet-transport rings; NULL for one-NF direct mode. */
        void *rx_ring;                            /* struct rte_ring * */
        void *tx_ring;                            /* struct rte_ring * */

        /* Registered function table used by the native NF thread. */
        struct afxdp_nf_function_table *function_table;

        /* Per-NF stats */
        struct afxdp_nf_stats stats;

        /* Is this NF slot active? */
        bool active;
};


/*
 * Chain context — holds all NF chaining state.
 * Owned by the manager context.
 */
struct afxdp_chain_ctx {
        /* Human-readable label for stats display (e.g., "Port 0 (AF_XDP)") */
        char label[64];

        /* NF table (indexed by nf_id, supports up to AFXDP_MAX_NFS) */
        struct afxdp_nf nfs[AFXDP_MAX_NFS];

        /* Static chain order — nf_ids in execution sequence */
        uint16_t chain_order[AFXDP_MAX_CHAIN_LENGTH];

        /* Number of NFs in the active chain */
        uint16_t chain_length;

        /* Pre-allocated packet holder pool */
        struct afxdp_pkt_holder *holder_pool;
        uint32_t holder_pool_size;

        /* MPSC free-list for holders (rte_ring: multi-producer enqueue, single-consumer dequeue) */
        void *holder_free_ring;               /* struct rte_ring */

        /* true when holder_pool is embedded in the UMEM hugepage buffer */
        bool holder_pool_embedded;
        /* Back-reference to XSK socket for UMEM frame reclamation on drop */
        struct afxdp_socket_info *xsk;
};

/**************************** Manager Context *********************************/

/*
 * Top-level context holding all AF_XDP manager state.
 * Passed to init/run/cleanup functions.
 */
struct afxdp_manager_ctx {
        struct afxdp_config cfg;

        struct afxdp_umem_info *umem;
        void *packet_buffer;                  /* Raw allocated buffer             */
        struct afxdp_socket_info *xsk_socket;
        struct xdp_program *xdp_prog;

        uint64_t packet_buffer_size;          /* logical UMEM size (frames×frame) */
        uint64_t packet_buffer_size_aligned;  /* actual mmap size (2 MiB aligned) */
        pthread_t stats_thread;

        int xsk_map_fd;                       /* fd of the XSKMAP in the kernel */

        _Atomic sig_atomic_t global_exit;
        bool use_hugepages;                   /* true → munmap; false → free()    */
        bool hugepage_preallocated;           /* pre-alloc'd before rte_eal_init()*/
        /* Combined mode: UMEM lives in a DPDK memzone (reserved after EAL
         * init) so ONVM secondaries map it at the same address, and every
         * frame has a pinned mbuf. Native-only mode keeps the pre-EAL mmap. */
        bool umem_in_memzone;
        const void *umem_memzone;             /* const struct rte_memzone *  */
        uint32_t eal_socket_mem_mb;           /* EAL --socket-mem for UMEM node */
        int umem_numa_node;                   /* node selected by early scan      */
        int core_base;                        /* first CPU in validated NUMA plan */
        int port0_rx_core;
        int port0_tx_core;
        int manager_core;
        int port1_rx_core;
        int port1_tx_core;
        int native_nf_cores[AFXDP_MAX_CHAIN_LENGTH];
        int onvm_nf_cores[AFXDP_MAX_CHAIN_LENGTH];

        /* NF Chaining */
        struct afxdp_chain_ctx *chain;        /* Port 0 AF_XDP chain (NULL if disabled) */

        /* ---- Combined Architecture (Port 1 / ONVM compatibility) ---- */
        struct afxdp_socket_info *xsk_socket_dpdk;   /* AF_XDP Socket 1 (Slice B)  */
        struct xdp_program       *xdp_prog_dpdk;     /* XDP program on Port 1      */
        int                       xsk_map_fd_dpdk;   /* xsks_map fd for Port 1     */

#ifdef USE_COMBINED
        struct rte_mempool       *dpdk_mempool;      /* rte_mbuf pool for NF IPC   */
        pthread_t                 dpdk_rx_thread;
        bool                      dpdk_rx_thread_started;
        struct combined_onvm_control *onvm_control;
        struct crosschain_ipc_ctx    *crosschain;
#else
        void                     *dpdk_mempool;      /* placeholder when not combined */
#endif
};

#endif /* _ONVM_AFXDP_TYPES_H_ */
