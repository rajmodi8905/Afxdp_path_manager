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

                            onvm_afxdp_config.h

    Configuration defines, constants, and macros for the AF_XDP datapath.
    This file contains all tunable parameters for UMEM, ring sizes,
    batch processing, and XDP attachment modes.

******************************************************************************/

#ifndef _ONVM_AFXDP_CONFIG_H_
#define _ONVM_AFXDP_CONFIG_H_

#ifndef AFXDP_BUILD_COMMIT
#define AFXDP_BUILD_COMMIT "unknown"
#endif
#ifndef AFXDP_BUILD_TREE_STATE
#define AFXDP_BUILD_TREE_STATE "unknown"
#endif
#ifndef AFXDP_BUILD_LIBXDP
#define AFXDP_BUILD_LIBXDP "unknown"
#endif
#ifndef AFXDP_BUILD_LIBBPF
#define AFXDP_BUILD_LIBBPF "unknown"
#endif

/***********************UMEM Configuration************************************/

/* Number of UMEM frames available for packet storage.
 * Each frame holds exactly one packet. Must be a power of 2. */
#ifndef AFXDP_NUM_FRAMES
#define AFXDP_NUM_FRAMES         65536
#endif

/* Size of each UMEM frame in bytes.
 * XSK_UMEM__DEFAULT_FRAME_SIZE is typically 4096 (one page). */
#ifndef AFXDP_FRAME_SIZE
#define AFXDP_FRAME_SIZE         XSK_UMEM__DEFAULT_FRAME_SIZE
#endif

/* Sentinel value indicating an invalid/unallocated UMEM frame address */
#define AFXDP_INVALID_UMEM_FRAME UINT64_MAX

/*********************Ring Size Configuration**********************************/

/* Number of descriptors in the RX ring (consumer ring, kernel → user).
 * Larger values reduce the chance of packet drops under burst. */
#ifndef AFXDP_RX_RING_SIZE
#define AFXDP_RX_RING_SIZE       8192
#endif

/* Number of descriptors in the TX ring (producer ring, user → kernel).
 * Should match or exceed the expected TX burst. */
#ifndef AFXDP_TX_RING_SIZE
#define AFXDP_TX_RING_SIZE       8192
#endif

/* Number of descriptors in the Fill ring.
 * Used by userspace to provide empty buffers for the kernel to fill. */
#ifndef AFXDP_FILL_RING_SIZE
#define AFXDP_FILL_RING_SIZE     8192
#endif

/* Number of descriptors in the Completion ring.
 * Used by the kernel to notify userspace that TX buffers are done. */
#ifndef AFXDP_COMP_RING_SIZE
#define AFXDP_COMP_RING_SIZE     8192
#endif

/*
 * Frames outstanding in the kernel must never exceed the RX ring.
 *
 * Each socket bootstraps AFXDP_FILL_RING_SIZE frames, and both refill paths
 * (afxdp_refill_fill_ring and combined_dpdk_rx) only replace frames that came
 * back on the RX ring. So the kernel never holds more than
 * AFXDP_FILL_RING_SIZE frames, and with the assertion below the RX ring
 * always has room for every one of them: overload shows up as NIC
 * rx_out_of_buffer drops, never as an XSK RX-ring overflow.
 *
 * Why this matters: on mlx5 zero copy (kernel 6.8), an RX-ring overflow makes
 * the driver recycle frames that user space still owns and deliver them
 * again (tests/zc_proof/checkpoints.md, checkpoint 3, E4 runs).
 */
_Static_assert(AFXDP_FILL_RING_SIZE <= AFXDP_RX_RING_SIZE,
               "frames handed to the kernel (fill ring) must fit in the RX ring");

/********************Batch Processing Configuration***************************/

/* Maximum number of packets to process in a single RX batch.
 * Larger batch sizes amortize syscall and ring overhead but increase latency. */
#ifndef AFXDP_RX_BATCH_SIZE
#define AFXDP_RX_BATCH_SIZE      256
#endif

/* Fill-ring refill granularity (P2 interventions; both default to the
 * historical behaviour). AFXDP_FILL_REFILL_BATCH caps the frames one refill
 * attempt posts; AFXDP_FILL_REFILL_MIN > 1 defers a refill until at least
 * that many RX descriptors are owed. Do not lower AFXDP_RX_BATCH_SIZE for
 * this: the frame allocator and free path clamp their bursts to it. */
#ifndef AFXDP_FILL_REFILL_BATCH
#define AFXDP_FILL_REFILL_BATCH  AFXDP_RX_BATCH_SIZE
#endif
#ifndef AFXDP_FILL_REFILL_MIN
#define AFXDP_FILL_REFILL_MIN    1
#endif
_Static_assert(AFXDP_FILL_REFILL_BATCH >= 1 &&
               AFXDP_FILL_REFILL_BATCH <= AFXDP_RX_BATCH_SIZE,
               "refill batch must be within 1..AFXDP_RX_BATCH_SIZE");
_Static_assert(AFXDP_FILL_REFILL_MIN >= 1 &&
               AFXDP_FILL_REFILL_MIN <= AFXDP_FILL_REFILL_BATCH,
               "refill minimum must be within 1..AFXDP_FILL_REFILL_BATCH");

/* Maximum number of packets to process in a single TX batch. */
#ifndef AFXDP_TX_BATCH_SIZE
#define AFXDP_TX_BATCH_SIZE      256
#endif

/**********************Stats Configuration************************************/

/* Interval (in seconds) between statistics printouts */
#define AFXDP_STATS_INTERVAL     2

/**********************Threading Configuration********************************/

/* Number of RX threads (one per AF_XDP socket / NIC queue). */
#define AFXDP_NUM_RX_THREADS         1

/* Number of TX threads. Drains NF tx_rings and submits
 * packets to the AF_XDP socket for NIC egress. */
#define AFXDP_NUM_TX_THREADS         1

/* Number of auxiliary management threads (stats, TTL/pkt-limit
 * checks, graceful shutdown coordination). */
#define AFXDP_NUM_MGR_AUX_THREADS    1

/* Number of wakeup threads. Ensures the process can respond
 * to SIGINT/SIGTERM even when the RX thread is in a tight
 * busy-wait loop with no syscall to interrupt. Also serves
 * as a hook for future shared-core NF wakeup support. */
#define AFXDP_NUM_WAKEUP_THREADS     0

/* Base CPU core to start pinning threads to. 
 * Important for NUMA optimization (e.g., set to 24 for NUMA node 3) */
#define AFXDP_BASE_CORE              16

/**********************XSKMAP Configuration***********************************/

/* Maximum number of AF_XDP sockets in the XSKMAP (one per RX queue).
 * This must match the max_entries in the kernel-side BPF map definition. */
#define AFXDP_MAX_SOCKETS        64

/**********************XDP Attachment Defaults*********************************/

/* Default network interface name if none is specified */
#define AFXDP_DEFAULT_IFNAME     "eth0"

/* Default RX queue index to bind the AF_XDP socket to */
#define AFXDP_DEFAULT_QUEUE_ID   0

/* Default path where the compiled eBPF kernel object resides.
 * This is loaded and attached to the NIC by the userspace manager. */
#define AFXDP_DEFAULT_XDP_OBJ    "afxdp/af_xdp_kern.o"

/* Default XDP program section name inside the .o ELF file */
#define AFXDP_DEFAULT_XDP_PROG   "xdp_sock_prog"

/**********************Backpressure Thresholds********************************/

/* High watermark: fraction of ring fullness (0.0 - 1.0) above which
 * the manager considers the downstream NF congested. */
#define AFXDP_HIGH_WATERMARK     0.8

/* Low watermark: fraction of ring fullness below which the NF is
 * considered recovered from congestion. */
#define AFXDP_LOW_WATERMARK      0.2

/**********************Resource Limits****************************************/

/* Allow unlimited locking of memory (required for UMEM registration).
 * If your system uses cgroups memory accounting (kernel >= 5.11),
 * you may not need this. */
#define AFXDP_RLIMIT_MEMLOCK     RLIM_INFINITY

/**********************NF Management Constants********************************/

/* Maximum number of NFs supported in AF_XDP mode.
 * Each NF gets its own XSK socket in the XSKMAP. */
#define AFXDP_MAX_NFS            64

/**********************Native NF Chaining Constants*****************/

/* Maximum number of NFs in a single static chain. */
#define AFXDP_MAX_CHAIN_LENGTH       8

/* Number of entries in each per-NF SPSC ring. Must be a power of 2. */
/* Depth of each ONVM NF's rx/tx ring (stock ONVM: NF_QUEUE_RINGSIZE, 16384).
 * NFs find their rings by name, so the manager alone decides the depth. Deep
 * rings let a transient backlog hold tens of thousands of frames, long enough
 * to fall out of cache, so a chain that briefly falls behind can stay behind. */
#ifndef COMBINED_NF_QUEUE_RINGSIZE
#define COMBINED_NF_QUEUE_RINGSIZE 16384
#endif
_Static_assert((COMBINED_NF_QUEUE_RINGSIZE & (COMBINED_NF_QUEUE_RINGSIZE - 1)) == 0,
               "ONVM NF ring depth must be a power of two");

#ifndef AFXDP_NF_RING_SIZE
#define AFXDP_NF_RING_SIZE           16384
#endif

/* Maximum burst size when dequeue-ing from an NF ring. */
#ifndef AFXDP_NF_RING_BURST
#define AFXDP_NF_RING_BURST          256
#endif

/* Total number of packet holders available in the system.
 * Should generally match AFXDP_NUM_FRAMES. */
#ifndef AFXDP_PKT_HOLDER_POOL_SIZE
#define AFXDP_PKT_HOLDER_POOL_SIZE   131072
#endif

/* Size (bytes) of one afxdp_pkt_holder element. */
#define AFXDP_HOLDER_ELEMENT_SIZE    24

/* Total bytes for the embedded holder pool, appended after UMEM frames. */
#define AFXDP_HOLDER_REGION_BYTES    ((uint64_t)AFXDP_PKT_HOLDER_POOL_SIZE * AFXDP_HOLDER_ELEMENT_SIZE)

/* NF action constants — set by the NF handler callback in pkt_meta.action. */
#define AFXDP_NF_ACTION_DROP         0   /* Drop the packet                */
#define AFXDP_NF_ACTION_NEXT         1   /* Forward to next NF in chain    */
#define AFXDP_NF_ACTION_TONF         2   /* Send to a specific NF (by id)  */
#define AFXDP_NF_ACTION_OUT          3   /* Transmit out of NIC (egress)   */

/* Maximum number of NF types that can be registered in the NF registry. */
#define AFXDP_MAX_NF_TYPES           32

/**********************Cross-Chain IPC Configuration*************************/

/* Directional IPC rings carry crosschain_desc pointers, never packet bytes. */
#ifndef AFXDP_IPC_RING_SIZE
#define AFXDP_IPC_RING_SIZE              8192
#endif
#ifndef AFXDP_IPC_BURST
#define AFXDP_IPC_BURST                  256
#endif
#ifndef AFXDP_IPC_DESC_POOL_SIZE
#define AFXDP_IPC_DESC_POOL_SIZE         32767
#endif

/* O2A may only borrow Slice-A frames above the hardware RX reserve. */
#ifndef AFXDP_IPC_SLICE_A_FREE_RESERVE
#define AFXDP_IPC_SLICE_A_FREE_RESERVE   AFXDP_FILL_RING_SIZE
#endif

/* Manager-owned native metadata bit. Version 1 permits one crossing only. */
#define AFXDP_PKT_FLAG_CROSSCHAIN_DONE   (1u << 31)

/**********************Combined Architecture (Silo Partitioning)*************/

/* In combined mode, the UMEM is split into two non-overlapping slices:
 *   Slice A: frames [0, SLICE_A_FRAMES)           — AF_XDP Port 0
 *   Slice B: frames [SLICE_A_FRAMES, NUM_FRAMES)  — ONVM-compatible Port 1
 * Each port's Fill Ring is populated ONLY with offsets from its slice,
 * ensuring no DMA collision between the two NIC ports. */
#define AFXDP_SLICE_A_START          0
#define AFXDP_SLICE_A_FRAMES         (AFXDP_NUM_FRAMES / 2)  /* 32768 */
#define AFXDP_SLICE_B_START          (AFXDP_NUM_FRAMES / 2)
#define AFXDP_SLICE_B_FRAMES         (AFXDP_NUM_FRAMES / 2)  /* 32768 */

/**********************Logging Macros*****************************************/

#define AFXDP_LOG_INFO(fmt, ...)  fprintf(stdout, "[AFXDP INFO] " fmt "\n", ##__VA_ARGS__)
#define AFXDP_LOG_ERR(fmt, ...)   fprintf(stderr, "[AFXDP ERROR] " fmt "\n", ##__VA_ARGS__)
#define AFXDP_LOG_WARN(fmt, ...)  fprintf(stderr, "[AFXDP WARN] " fmt "\n", ##__VA_ARGS__)

/**********************Hugepage Pool Partitioning*****************************/

/* Size of one x86 large (2 MiB) hugepage in bytes. */
#define AFXDP_HUGEPAGE_SIZE          (2ULL * 1024 * 1024)

/* Raw UMEM size: AFXDP_NUM_FRAMES frames of AFXDP_FRAME_SIZE each. */
#define AFXDP_UMEM_TOTAL_BYTES       ((uint64_t)AFXDP_NUM_FRAMES * AFXDP_FRAME_SIZE)

/* Full buffer size: UMEM frames + embedded holder pool. */
#define AFXDP_BUFFER_TOTAL_BYTES     (AFXDP_UMEM_TOTAL_BYTES + AFXDP_HOLDER_REGION_BYTES)

/* Actual mmap size — rounded up to the next 2 MiB boundary so the allocation
 * covers whole hugepages. Includes both the kernel UMEM region and the
 * userspace-only holder pool appended at the tail. */
#define AFXDP_UMEM_HUGEPAGE_ALIGNED (((AFXDP_BUFFER_TOTAL_BYTES) + AFXDP_HUGEPAGE_SIZE - 1) & ~(AFXDP_HUGEPAGE_SIZE - 1))

/* Maximum memory (MB per NUMA socket) that the DPDK EAL is permitted to claim from the hugepage pool.*/
#define AFXDP_DPDK_SOCKET_MEM_MB     128

/* Zero-copy combined mode: the UMEM memzone and the two pinned frame pools.
 * Pool B is named PKTMBUF_POOL_NAME (onvm_common.h): it is also the ONVM
 * packet pool, so stock NFs that allocate get a Slice-B UMEM frame. */
#define AFXDP_UMEM_MEMZONE_NAME      "afxdp_umem"
#define AFXDP_ZC_POOL_A_NAME         "afxdp_frames_A"
/* EAL memory for the 2 x 32768 mbuf headers (~13 MB) plus headroom. */
#define AFXDP_ZC_POOL_SOCKET_MEM_MB  32

/* Returned by afxdp_get_nic_numa_node() when the NIC's NUMA node cannot be determined (single-socket machine or sysfs unavailable). */
#define AFXDP_NUMA_NODE_UNKNOWN      (-1)

#endif /* _ONVM_AFXDP_CONFIG_H_ */
