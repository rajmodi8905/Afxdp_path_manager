# Zero-copy design and verification

The manager keeps NICs bound to their kernel drivers while exposing AF_XDP
frames to native NFs and ordinary ONVM/DPDK secondary processes. Zero copy here
means no packet-payload copy after NIC DMA into UMEM on supported routes.
Ethernet header edits and copies of pointers or routing metadata still occur.
The old design copied twice per Port 1 packet and once per IPC crossing.
Its cycles and cache misses per delivered packet increased with frame size;
the interleaved A/B measurements in the README quantify that cost.

## Memory and representation

In combined mode, `afxdp_configure_umem` reserves the `afxdp_umem` DPDK memzone
**after EAL initialization**. The primary and secondaries map its 256 MiB at
the same virtual address. It contains 65,536 aligned 4 KiB frames: Slice A
belongs to Port 0, Slice B to Port 1, with 32,768 frames each. Rings have 8,192
entries per socket. These sizes are compile-time defaults, not multi-queue
scaling support. EAL, mbuf metadata, holders and rings consume additional memory.

`afxdp_create_frame_pool` calls `rte_pktmbuf_pool_create_extbuf` once per slice.
There is one permanent pinned external-buffer mbuf for each frame. The
`frame_mbuf` table maps a frame index to that mbuf; pool cache size is zero.
Pool B has ONVM's expected name, `MProc_pktmbuf_pool`. An NF's ordinary
`rte_pktmbuf_free` thus returns the pinned frame to its home pool. Allocating
from that pool acquires a frame; it does not allocate a second payload buffer.
Native-only mode retains its original ring allocator rather than these pools.

RX descriptors address packet data (normally including a headroom offset).
Ownership accounting canonicalizes addresses to the aligned frame base;
packet access and TX retain the data offset. Never substitute the base address
for the packet address when submitting TX or handling NF prepend/adjust edits.

```mermaid
flowchart LR
  P0[Port 0 RX: Slice A] --> N[Native chain: frame holders]
  P1[Port 1 RX: Slice B] --> M[Permanent pinned mbuf]
  M --> O[ONVM secondaries]
  N --> T0[Port 0 TX]
  O --> T1[Port 1 TX]
  N -->|A2O: frame_as_mbuf| O
  O -->|O2A: export_o2a_zero_copy| N
  T0 --> C[Completion: find frame home]
  T1 --> C
  C --> A[Pool A]
  C --> B[Pool B: MProc_pktmbuf_pool]
```

## Routes and ownership

1. **Native Port 0:** RX consumes a frame from the kernel. A small native holder
   carries its address, length and routing metadata through native NF rings.
   Normal TX sends that same data address on Port 0. Releasing the RX ring
   descriptor is distinct from releasing the frame.
2. **Port 1 RX:** `combined_dpdk_rx` looks up the received frame's permanent
   mbuf, sets its packet metadata and queues it to ONVM. It does not copy RX
   bytes or allocate a heap-backed packet. NFs operate directly on UMEM.
3. **Port 1 TX:** `combined_dpdk_tx` applies the boundary guard and uses the
   resulting frame-plus-data-offset as the AF_XDP TX descriptor. The mbuf
   remains owned by TX until completion; freeing it immediately would permit
   another packet to overwrite bytes while the NIC reads them.
4. **A2O:** the IPC descriptor carries frame address and routing metadata.
   `frame_as_mbuf` exposes the same frame's permanent mbuf to the target ONVM
   service. The source must stop using the holder after successful handoff.
5. **O2A:** `export_o2a_zero_copy` guards the mbuf, then transfers its original
   frame into a native holder. There is no intermediate Slice-A borrow or
   payload copy. A failed ring enqueue follows the drop/return path once.
6. **Peer-slice traffic:** `afxdp_frame_home_socket` selects the owning slice
   even when the frame was transmitted on the other port. TX completion and
   drops return it to that home pool, never to the transmitting port's pool.

A successful ring enqueue transfers ownership. A failed enqueue leaves the
sender responsible for disposal. A packet crosses at most once; the routing
metadata prevents A2O/O2A loops. Reflection of Ethernet addresses occurs at
final physical egress.

## Boundary guard and NF contract

`afxdp_zc_mbuf_to_frame` in `onvm_afxdp_frames.c` accepts only a single segment
(`nb_segs == 1`, `next == NULL`), mbuf reference count one, pinned external
buffer with external reference count one, aligned buffer in the shared UMEM,
correct slice pool, nonempty packet, equal `data_len` and `pkt_len`, and data
within its frame's buffer bounds. Validation builds also check exact identity
against `frame_mbuf`. The function returns the data address or an error.
Callers drop rejected shapes and increment `unsupported_mbuf`; they never
fall back to copying. The manager currently limits packet data to 1,024 bytes
excluding FCS even though the underlying frames have more room.

NFs must preserve this contract: no multi-segment chains, buffer replacement,
re-attachment, or shared references at a handoff. A clone must never outlive
its original: the last external-buffer free can call a function pointer from
the primary's address space, crashing a secondary. `simple_forward` and
`bridge` comply. Compatibility covers NFs that obey these constraints, not
arbitrary DPDK code.

## Refill and hardware hazards

Both ports bootstrap a bounded fill supply and refill only the debt created
by consumed RX descriptors (`fill_refill_debt`, including the Port 1 received
count). Free fill-ring slots alone do not authorize more postings. This keeps
`posted - received <= RX ring size`. A compile-time
`_Static_assert(AFXDP_FILL_RING_SIZE <= AFXDP_RX_RING_SIZE)` protects the rule.

On the tested mlx5/kernel 6.8 stack, prototype RX overflow recycled frames
that user space still owned. A stalled-worker reproduction failed without
the cap and passed with it; this is an observed hazard, not a claim about
all drivers or an identified upstream kernel fix. Pin queue IRQs away from
busy-poll workers and prevent irqbalance moving them during measurement.

Zero all libxdp ring structures before socket/UMEM creation. libxdp 1.6.3
leaves some cached producer/consumer indexes unset; intentionally dirty
prototype structs caused phantom completions and frames never posted by the
receiving socket. The manager uses zero-initialized allocations.

```mermaid
stateDiagram-v2
  [*] --> Free
  Free --> Kernel: acquire pinned mbuf and post fill
  Kernel --> RXOwned: consume RX descriptor
  RXOwned --> Native: native holder
  RXOwned --> ONVM: permanent mbuf
  Native --> ONVM: A2O transfers ownership
  ONVM --> Native: O2A transfers ownership
  Native --> TX: submit original data address
  ONVM --> TX: guard then submit
  Native --> Free: drop to home pool
  ONVM --> Free: drop/free to home pool
  TX --> Free: completion on either socket
```

This diagram expresses ownership, not every validation enum. Validation builds
check legal frame transitions and duplicate returns. Dequeuing a descriptor,
transferring a holder, submitting TX and receiving completion are separate
ownership events.

## Failure handling and evidence limits

ONVM restarts allocate fresh rings for the NF instance. Shutdown stops workers
and supervised NFs, drains owned queues and completions, then emits
`frame_audit`: `free + kernel_fill + tx_inflight == frames`. Both `unaccounted`
and `overcounted` must be zero. Frames still posted to the kernel are accounted
for, not falsely described as free. The audit is an accounting check; it is
not a general transactional recovery guarantee for arbitrary NFs killed at
arbitrary instructions or corrupting shared memory.

Historical verification at the archival commit recorded in
`results/provenance.json` includes:

- Prototype wire markers, receive/transmit address identity and global
  ownership transitions for off/A2O/O2A/bidirectional routes.
- Thirty prototype NF SIGKILLs under load with quiescent reclaim. These are
  distinct from six real-manager `bridge` restart tests (three SIGTERM and
  three SIGKILL), all with 65,536 frames accounted for.
- Validation-build gates with zero illegal transitions and duplicate returns.
- A libc `memcpy` uprobe audit during five seconds of prototype bidirectional
  traffic: zero packet-sized calls. This does not instrument inlined
  `rte_memcpy`; source/binary checks and address identity complement it.
- Twenty-four interleaved ONVM copy/zero-copy A/B runs with valid generator,
  packet integrity and cleanup checks. Historical bidirectional correctness
  observations are separate from the final four-hop O2A/KNI matrix.

Local `make test` checks helper bounds, pinned-mbuf ownership, IPC rejection
and packaging invariants. It does not rerun these historical NIC experiments.
See [reproduction instructions](reproducing.md) and [review status](review-status.md)
for archived commands, new hardware evidence and remaining evaluation work.

## Trust and isolation

The manager and NFs are trusted participants in one shared address space backed
by hugepages. Any NF can corrupt other packets or metadata; this is comparable
to ONVM's shared-memory trust model, not FLASH-ZR packet isolation. Boundary
guards validate representation and ownership, not malicious writes. Hardening
would require separate protection domains or copying and a measured cost.
