# Combined AF_XDP Manager

This directory contains the native AF_XDP datapath and the AF_XDP-to-openNetVM
compatibility boundary used by the combined manager. The implementation is a
correctness prototype. A successful build or idle run is not a throughput,
latency, loss, CPU-efficiency, or paper-readiness result.

The current host profile is in `config/paper-combined.env`:

| Role | Interface | NUMA node | Path |
|---|---|---:|---|
| DUT Port 0 | `enp129s0f0np0` | 3 | native AF_XDP `simple_forward` |
| DUT Port 1 | `enp129s0f1np1` | 3 | ONVM compatibility chain |
| Generator for Port 0 | `enp193s0f0np0` | 2 | independent physical link |
| Generator for Port 1 | `enp193s0f1np1` | 2 | independent physical link |

The two generator links are driven simultaneously during the traffic gate.
Runtime packet handoff between the chains is available through two manager-local
DPDK rings and is disabled by default. With cross-chain mode `off`, each chain
returns traffic through the same physical port on which it arrived. With a
crossing enabled, the packet continues through the configured target stage and
leaves through that chain's physical port.

At final physical egress the manager swaps the Ethernet source and destination
exactly once, addressing the frame back to the generator attached to that port.
This prevents an unchanged DUT destination MAC from being hairpinned
indefinitely by the mlx5 embedded switch. Cross-chain conversion never performs
this reflection; the final egress owner does it after all NF processing.

## Architecture

Both hardware-facing ports use manager-owned XDP programs and AF_XDP sockets;
the combined datapath does not configure a DPDK Ethernet device or the DPDK
AF_XDP PMD. The manager creates one UMEM registration. Port 0 owns Slice A and
Port 1 creates a shared-UMEM XSK owning Slice B. Frames are checked for
alignment, global bounds, slice ownership, and (in validation builds) legal
state transitions.

Port 0 keeps packet payloads in UMEM throughout its native chain. A small
preallocated holder contains only the original frame address, length, and
native metadata. The AF_XDP RX and TX rings are the physical ingress/egress
endpoints; DPDK `rte_ring` packet transport is used for native NF holder
handoffs and, when enabled, descriptor-only cross-chain handoffs. A one-NF
`simple_forward` chain creates no native NF transport rings
and executes endpoint-direct on the Port 0 RX worker. The current two-NF test
profile uses the explicit manager-routed topology `AF_XDP RX -> NF0 RX/TX
rte_rings -> manager TX -> NF1 RX/TX rte_rings -> manager TX -> AF_XDP TX`.
Only holder pointers cross those rings. No native packet bytes are copied;
final reflection only swaps Ethernet MACs in place.

Port 1 and the cross-chain handoffs are zero copy as well. In combined mode
the UMEM is a DPDK memzone (reserved after `rte_eal_init()`, so ONVM NF
secondaries map it at the same address) and each slice's frame allocator is a
pinned-external-buffer mbuf pool with exactly one permanent `rte_mbuf` per
UMEM frame. Slice B's pool is the ONVM packet pool (`MProc_pktmbuf_pool`).
An ONVM NF therefore receives the UMEM frame itself as an mbuf, and an mbuf
leaving ONVM is transmitted (or handed to the native chain) as its own frame.
Only metadata is written at these boundaries; payload bytes never move after
the NIC writes them. See "Zero-copy representation" below.

The manager publishes the standard ONVM shared ABI objects and supervises the
existing `simple_forward` service 1 and `bridge` service 2 binaries as DPDK
secondary processes. Those NF sources are not modified for the combined mode.

The current two-NF node-3 test profile assigns core 24 to Port 0 RX, core 25 to
native manager TX/routing, cores 26-27 to the two native `simple_forward` NFs,
cores 28-29 to Port 1 RX/TX, and cores 30-31 to the two external ONVM NFs.
Statistics/control uses core 1. Core assignments can be supplied with
`AFXDP_MANAGER_CORE`, `AFXDP_NATIVE_NF_CORES`, and `AFXDP_ONVM_NF_CORES`; the
launcher rejects overlaps and cores outside the enabled EAL set.

## Two-NF threading and packet ownership model

The following model describes a two-NF combined run: Port 0 uses
`simple_forward,simple_forward`, while Port 1 uses the supervised ONVM
`simple_forward` service followed by the `bridge` service. The NIC-facing
endpoints on both ports are AF_XDP rings. DPDK `rte_ring` objects are used only
inside the service chains; neither physical port is configured as a DPDK
Ethernet device.

### Port 0: native zero-copy AF_XDP chain

The complete Port 0 path is:

```text
NIC queue 0
  -> XDP redirect / XSKMAP
  -> AF_XDP RX ring (Slice A xdp_desc)
  -> Port 0 RX thread
  -> NF0 RX rte_ring (afxdp_pkt_holder *)
  -> native NF0 thread
  -> NF0 TX rte_ring (afxdp_pkt_holder *)
  -> Port 0 TX/routing thread
  -> NF1 RX rte_ring (same afxdp_pkt_holder *)
  -> native NF1 thread
  -> NF1 TX rte_ring (same afxdp_pkt_holder *)
  -> Port 0 TX/routing thread
  -> AF_XDP TX ring (Slice A xdp_desc)
  -> NIC queue 0
  -> AF_XDP Completion ring
  -> Slice A free-frame rte_ring
  -> AF_XDP Fill ring
```

The kernel receives a frame into a Slice A UMEM address previously published
by userspace on the AF_XDP Fill ring. XDP redirects queue 0 to the XSKMAP, and
the kernel publishes an `xdp_desc` containing that UMEM address and length on
the AF_XDP RX ring. These four AF_XDP rings have fixed ownership: the Port 0 RX
thread consumes RX and produces Fill, while the Port 0 TX/routing thread
produces TX and consumes Completion. They are not `rte_ring` objects.

The Port 0 RX thread, pinned to core 24 in the current profile, first limits
its RX peek to the free capacity of NF0's RX ring so congestion propagates
back toward the kernel. For every received descriptor it allocates a
preallocated `struct afxdp_pkt_holder` and records:

- `desc.umem_addr`: the original Slice A UMEM frame address;
- `desc.len`: the packet length; and
- `meta`: the action, chain position, destination, and flags used for routing.

It then enqueues the holder pointer—not the packet bytes—onto NF0's RX
`rte_ring`. The holder is 24 bytes; the Ethernet frame remains at the same UMEM
address for its entire lifetime.

Each native NF has one RX and one TX DPDK `rte_ring`, each with 8,192 entries.
RX rings use multi-producer/single-consumer mode because a configured O2A
importer and the preceding native router can both inject at an arbitrary stage.
TX rings remain single-producer/single-consumer. With IPC disabled, the table
below still has one active producer per ring:

| Ring | Producer | Consumer | Ring element |
|---|---|---|---|
| NF0 RX | Port 0 RX thread | native NF0 thread | `struct afxdp_pkt_holder *` |
| NF0 TX | native NF0 thread | Port 0 TX/routing thread | `struct afxdp_pkt_holder *` |
| NF1 RX | Port 0 TX/routing thread | native NF1 thread | `struct afxdp_pkt_holder *` |
| NF1 TX | native NF1 thread | Port 0 TX/routing thread | `struct afxdp_pkt_holder *` |

The native NF0 and NF1 threads, pinned to cores 26 and 27 respectively,
dequeue holder pointers in bursts. The `simple_forward` handler changes only
the holder metadata to `AFXDP_NF_ACTION_NEXT`; it does not allocate an mbuf or
copy the packet. Before dequeuing, each NF bounds the burst by the free space
in its own TX ring, then enqueues the same holder pointers to that TX ring.

The Port 0 TX/routing thread, pinned to core 25, is both the inter-NF router
and the AF_XDP egress owner. It drains NF TX rings from downstream to upstream.
For NF0 it dequeues holder pointers, advances `meta.chain_index`, and bulk
enqueues the same pointers to NF1's RX ring. For NF1 it reserves AF_XDP TX
descriptors, swaps the source and destination MAC addresses in place in the
original UMEM frame, and writes the holder's address and length to the TX
descriptors. It returns the small holder to the holder free pool as soon as
the descriptor is submitted, but the UMEM frame remains TX-owned.

After the NIC transmits the frame, the kernel publishes its address on the
AF_XDP Completion ring. The same Port 0 TX/routing thread consumes Completion
and returns the frame address to the Slice A free-frame `rte_ring`. The Port 0
RX thread later takes free addresses from that allocator and publishes them on
the AF_XDP Fill ring. The holder free pool is a separate DPDK `rte_ring` with
multi-producer enqueue and single-consumer dequeue: RX allocates holders,
while RX, NF, or TX error paths can return them. Neither support pool is an
extra packet-data hop.

Consequently, the native two-NF path performs no payload copy. The same Slice
A bytes are referenced by the RX descriptor, both NFs, and the TX descriptor;
only the Ethernet MAC fields are modified at final reflection.

### Port 1: ONVM compatibility chain over AF_XDP

The complete Port 1 path is:

```text
NIC queue 0
  -> XDP redirect / XSKMAP
  -> AF_XDP RX ring (Slice B xdp_desc)
  -> Port 1 compatibility RX thread
  -> the frame's own pinned rte_mbuf (metadata only, no copy)
  -> ONVM service 1 RX rte_ring (rte_mbuf *)
  -> simple_forward secondary-process NF thread
  -> ONVM service 1 TX rte_ring (same rte_mbuf *)
  -> Port 1 TX/routing thread
  -> ONVM service 2 RX rte_ring (same rte_mbuf *)
  -> bridge secondary-process NF thread
  -> ONVM service 2 TX rte_ring (same rte_mbuf *)
  -> Port 1 TX/routing thread
  -> zero-copy guard, then the mbuf's own frame (buf_addr - UMEM + data_off)
  -> AF_XDP TX ring (same frame)
  -> NIC queue 0
  -> AF_XDP Completion ring
  -> the frame's home pool (Slice B, or Slice A for an A2O packet)
  -> AF_XDP Fill ring
```

The Port 1 compatibility RX thread, pinned to core 28, owns Port 1's AF_XDP RX
and Fill rings. For each Slice B RX descriptor it takes the frame's permanent
pinned mbuf, resets its metadata, sets `data_off` to the packet's offset in the
frame, the lengths, `m->port = 1` and the `struct onvm_pkt_meta`, and enqueues
that `struct rte_mbuf *` onto the RX ring of ONVM service 1. The payload stays
where the NIC wrote it. The Fill ring is refilled by exactly the number of RX
descriptors consumed (`fill_refill_debt`), on every loop pass, so frames held
by NFs cannot starve it and the kernel never holds more frames than the RX
ring can take.

The combined manager publishes the normal openNetVM shared memzones,
mempools, message queue, service table, and per-NF rings. Each NF RX and TX
queue is a DPDK `rte_ring` created with `RING_F_SC_DEQ`; the queue has a single
consumer and retains DPDK's default multi-producer enqueue support. Packet
queues carry `struct rte_mbuf *`, and the NF control/message queues carry
`struct onvm_nf_msg *`. For the two-NF data path the ownership is:

| Ring | Producer | Consumer | Ring element |
|---|---|---|---|
| service 1 RX | Port 1 compatibility RX thread | service 1 NF thread | `struct rte_mbuf *` |
| service 1 TX | service 1 NF thread | Port 1 TX/routing thread | `struct rte_mbuf *` |
| service 2 RX | Port 1 TX/routing thread | service 2 NF thread | `struct rte_mbuf *` |
| service 2 TX | service 2 NF thread | Port 1 TX/routing thread | `struct rte_mbuf *` |

Service 1 is the stock `simple_forward` binary running as a DPDK secondary
process. Its NFLib packet thread is pinned to core 30, dequeues mbuf pointers
from its RX queue, runs the handler, sets `ONVM_NF_ACTION_TONF` with service 2
as the destination, and enqueues the same pointers to its TX queue. No payload
copy occurs inside the NF or at this ring handoff.

The Port 1 TX/routing thread, pinned to core 29, drains all running ONVM NF TX
queues. It consumes service 1's `TONF` result and enqueues the same mbuf pointer
to service 2's RX queue. Service 2 is the stock `bridge` binary running as a
second DPDK secondary process; its NFLib packet thread is pinned to core 31,
sets `ONVM_NF_ACTION_OUT`, and returns the same pointer through service 2's TX
queue.

When the Port 1 TX/routing thread consumes that `OUT` result, it checks the
mbuf with the zero-copy guard (one segment, refcnt 1, no live clone, a
pinned mbuf of one of the two frame pools, data inside the frame), swaps the
Ethernet MAC addresses in place, and submits the mbuf's own frame address and
length on the AF_XDP TX ring. An mbuf the guard refuses is freed and counted
as `unsupported_mbuf`; it is never copied. This thread is the sole Port 1 TX
and Completion owner: it kicks TX, consumes completed addresses (also while
egress is idle) and returns each frame to its home pool, which may be Slice
A's for a packet that arrived through A2O.

The auxiliary manager thread, pinned to core 1 in the current profile, does
not carry packets for either chain. It processes the ONVM lifecycle message
ring, supervises/restarts child NF processes, emits statistics, enforces the
runtime limit, and coordinates shutdown. The parent thread performs startup
and joins workers. Thus Port 1 copies no payload: ingress, the two ONVM NFs
and egress all use the same UMEM frame.

### Zero-copy representation

* UMEM: memzone `afxdp_umem` (UMEM frames plus the native holder pool), on the
  NICs' NUMA node, inside the EAL `--socket-mem` the manager computes.
* Pool A (`afxdp_frames_A`) and Pool B (`MProc_pktmbuf_pool`): pinned-extbuf
  mbuf pools of 32768 mbufs whose buffers are exactly Slice A / Slice B, cache
  size 0 (an NF free goes straight back to the shared pool; nothing can be
  stranded in, or torn with, the per-lcore cache of an NF that dies).
* Each socket's frame allocator is its slice's pool. The sockets are peers:
  a frame of the other slice that is freed, completed or validated on this
  side is routed to its home socket.
* NF contract: an NF may edit, prepend into the 256 B headroom, trim, drop
  (`rte_pktmbuf_free`) or allocate (it gets a Slice-B frame). It must not
  chain segments onto a packet it forwards, keep a reference, or let a clone
  outlive the original (a clone's last free would call a function pointer of
  the manager process inside the NF). The guard refuses those shapes.
* At shutdown the manager prints a `frame_audit` record: every frame must be
  free, posted to the kernel or in TX; `unaccounted` must be 0.

## Cross-chain IPC

The optional cross-chain transport has two exact-size SPSC rings:
`crosschain_a2o` carries native AF_XDP-to-ONVM descriptors, and
`crosschain_o2a` carries ONVM-to-native descriptors. A shared mempool supplies
fixed 32-byte descriptors. The packet payload is never stored in either ring.
An eventfd per direction wakes the receiving worker in poll mode; busy-poll
workers drain the same bounded bursts and alternate NIC and IPC priority to
avoid starvation.

Every queued IPC descriptor is the sole owner of one UMEM frame and records
its owner slice. A2O frames are Slice A; an O2A frame is whatever frame the
packet already has (Slice B when it arrived on Port 1). Ownership follows these
paths, with no payload copy and no frame allocation:

```text
A2O: native holder + Slice A frame
  -> A2O descriptor + Slice A frame
  -> the frame's own pinned rte_mbuf (metadata only)
  -> configured ONVM service

O2A: ONVM rte_mbuf (a UMEM frame's own mbuf, checked by the guard)
  -> O2A descriptor + that frame (buf_addr - UMEM + data_off)
  -> native holder injected at configured native position
```

The successful ring enqueue transfers ownership of both descriptor and frame
to the ring. The producer must not touch either again. The consumer returns the
descriptor to the shared pool only after conversion. After A2O the frame is
owned by its mbuf (an NF drop returns it to Pool A, Port 1 TX completion
returns it too); after O2A it is owned by the native holder and returns to its
home pool after Port 0 TX completion. Cleanup drains both rings and checks
descriptor-pool and frame-state conservation.

Crossing copies no payload: the handoff is end-to-end zero copy through ONVM
and the native chain.

The machine-readable cross-chain record exposes the Stage 11 aggregate
contract: `dpdk_to_afxdp_handoffs`, `afxdp_to_dpdk_handoffs`,
`handoff_packets`, `handoff_bytes`, `handoff_zero_copy_packets`,
`handoff_copy_packets`, `handoff_copy_bytes`, `handoff_failures`,
`handoff_ring_full`, `handoff_no_buffer`, `handoff_batch_count`, and
`handoff_batch_packets`. A handoff is complete only after target-runtime
injection. `handoff_zero_copy_packets` counts completed zero-copy handoffs;
the copy counters remain in the record and must stay 0, and
`unsupported_mbuf` counts O2A mbufs refused by the zero-copy guard. The JSON
names the mechanism (`zero-copy-umem-frame-as-mbuf`,
`zero-copy-mbuf-frame-as-umem`). The parallel
`benchmark_*` handoff counters select only frames carrying the reserved
benchmark EtherType and magic. They make controlled-count acceptance exact
without excluding ambient link traffic from the aggregate operational
counters.

Version 1 allows at most one crossing per packet. The manager preserves a
`CROSSCHAIN_DONE` flag in native and ONVM metadata, and a descriptor hop count
provides a second guard against A2O/O2A ping-pong. Final Ethernet reflection is
still performed only by the physical egress path.

The environment controls are:

| Variable | Meaning | Default |
|---|---|---:|
| `AFXDP_CROSSCHAIN_MODE` | `off`, `a2o`, `o2a`, or `bidir` | `off` |
| `AFXDP_A2O_AFTER_NATIVE` | 0-based native source position | `0` |
| `AFXDP_A2O_TARGET_SERVICE` | ONVM target service ID | `2` |
| `AFXDP_O2A_AFTER_SERVICE` | ONVM source service ID | `1` |
| `AFXDP_O2A_TARGET_NATIVE` | 0-based native target position | `1` |

The manager rejects invalid modes, missing services, and native positions
outside the configured chain. In particular, the default O2A target position
requires a native chain with at least two NFs; it is harmless while mode is
`off`.

## Ownership

Each socket has one ingress owner for RX and Fill and one egress owner for TX
and Completion. The per-slice free-frame rings use concurrency flags matching
their producers and consumers. A frame returns to its slice only after a drop
before TX or a TX completion. Port 1 mbufs have one owner at each compatibility,
NF-ring, NF, routing, or egress step.

ARP and management SSH traffic are passed to the kernel by the XDP program.
The traffic gate therefore installs temporary static neighbors for IPv4
traffic; ARP smoke traffic alone is not expected to increment XSK counters.
Because the paper profile owns queue 0 only, the traffic gate temporarily
reduces each DUT port to one combined channel and restores its previous channel
count on exit.

## Wait modes and cores

Without `-p`, datapath workers busy-poll. With `-p`, both AF_XDP ingress
workers use `poll()` and internal manager workers use bounded idle backoff.
Every report identifies the configured mode. The profile validates that every
assigned core belongs to the DUT ports' NUMA node and that the chain length
does not create an overlap.

## Build

Use the repository-pinned DPDK 20.05 tree and the libraries already installed
on the server. Do not install or upgrade dependencies as part of a validation
run.

```bash
cd /home/raj.modi/Afxdp_path_manager
RUN_ID=local-final STAGE=9 scripts/validate_combined.sh build
```

The validation driver runs the forbidden-path scan, allocator/header/copy/mbuf
tests, a clean XDP object build, a release combined build, a warning-as-error
validation build, and the two existing ONVM NF builds. Complete stdout, stderr,
and exit codes are saved under `logs/stage-9/<run-id>/`.

For a clean release binary suitable for capacity testing, use:

```bash
RUN_ID=release-build scripts/build_combined_release.sh
```

This wrapper also disables the unused mlx5 DPDK PMD at make-command scope. The
pinned DPDK configuration advertises that PMD, but its static mlx5 archives are
not present on this server and combined mode intentionally uses no DPDK
Ethernet PMD.

The direct build form is:

```bash
make -C onvm/onvm_mgr/afxdp clean all
make -C onvm/onvm_mgr clean MODE=COMBINED \
    RTE_SDK="$PWD/dpdk" RTE_TARGET=x86_64-native-linuxapp-gcc
make -C onvm/onvm_mgr -j2 MODE=COMBINED \
    RTE_SDK="$PWD/dpdk" RTE_TARGET=x86_64-native-linuxapp-gcc
```

Set `VALIDATION=1` for assertions, frame-state validation, lifecycle logging,
and warnings as errors. Release and validation objects must not be reused
across modes without a clean.

## Combined manager options

Application arguments follow the EAL `--` separator.

| Option | Meaning |
|---|---|
| `-d IFACE` | Port 0 native interface |
| `-D IFACE` | Port 1 ONVM-compatible interface |
| `-Q QUEUE` | AF_XDP queue on both ports |
| `-N` | native/driver XDP attach |
| `-S` | generic/SKB XDP attach |
| `-z` | require verified AF_XDP zero-copy; fail if unavailable |
| `-c` | explicitly request copy mode; incompatible with `-z` |
| `-C CHAIN` | named native chain; paper profile uses `simple_forward` |
| `--bench-native-only` | explicit Port 0-only benchmark mode; rejects `-D`, `-L`, `-W`, `-R`, and cross-chain IPC |
| `-R SECONDS` | ONVM NF readiness timeout |
| `-p` | poll/backoff wait mode |
| `-v` | periodic human and JSON health output |
| `-t SECONDS` | bounded runtime |

In `--bench-native-only` mode the combined binary still initializes EAL for
DPDK `rte_ring` support, but it does not allocate the Port 1 mbuf pool, create
ONVM shared state, launch secondary NF processes, create a Port 1 XSK, or start
the compatibility RX/TX workers. Its JSON `native_only_audit` record is a
runtime assertion of those invariants.

The guarded scripts construct the canonical command, including a real private
hugetlbfs mount and a unique EAL file prefix. Do not copy a placeholder
`--huge-dir`: EAL requires that path to be an existing hugetlbfs mount. Use the
server-validation commands below so setup, evidence capture, and restoration
are performed together.

## Server validation

The scripts are intentionally root-only because they temporarily modify
NUMA-local hugepage counts, mount a private hugetlbfs, attach XDP, and—for the
traffic gate—add test addresses/neighbors, alter channel counts, and optionally
use kernel pktgen. They record and restore the state they own and refuse to
replace existing XDP attachments, neighbors, or pktgen devices.

After authenticating sudo in a terminal:

```bash
cd /home/raj.modi/Afxdp_path_manager
sudo RUN_ID=server-idle scripts/run_combined_no_traffic_gate.sh
sudo RUN_ID=server-pktgen-l2-fix-20260919 scripts/run_combined_traffic_gate.sh
```

The idle gate runs busy and poll modes twice, requires both XDP attachments and
both ONVM services, checks zero-copy, confirms zero packet/copy/drop/error
counters, verifies stable free-frame depths, checks teardown, and proves an
immediate restart. The traffic gate sends simultaneous low-rate IPv4 traffic,
then bounded pktgen traffic when enabled, and requires independent positive
Port 0 native and Port 1 ONVM/copy counters.

To skip only the higher-rate pktgen phase while retaining the simultaneous ping
check:

```bash
sudo AFXDP_RUN_PKTGEN=0 RUN_ID=server-ping \
    scripts/run_combined_traffic_gate.sh
```

Evidence and the generated claim reports are stored under `logs/stage-9/`.
Each server run keeps manager stdout/stderr and exit codes, live XDP/XSKMAP and
thread/core state, per-NF child logs, interface counter snapshots, and a
`crosschain-config.env` recording the selected mode and crossing points. When
IPC is enabled, traffic and capacity runs also retain the machine-readable IPC
counter snapshots. The idle gate records a bounded outgoing packet decode from
each generator link so ambient traffic can be distinguished from manager
accounting. Performance claims remain explicitly unevaluated outside the
capacity harness.

For example, an A2O smoke run after native stage 0 into service 2 is:

```bash
sudo AFXDP_CROSSCHAIN_MODE=a2o \
    AFXDP_A2O_AFTER_NATIVE=0 AFXDP_A2O_TARGET_SERVICE=2 \
    AFXDP_RUN_PKTGEN=0 RUN_ID=server-a2o \
    scripts/run_combined_traffic_gate.sh
```

For O2A or bidirectional mode, configure a native chain containing the target
position, for example `AFXDP_NATIVE_CHAIN=simple_forward,simple_forward` with
`AFXDP_O2A_TARGET_NATIVE=1`.

### Saturation/capacity test

The destructive-to-traffic capacity harness requires a release binary and an
explicit confirmation variable. It drives both links concurrently with four
unbounded kernel-pktgen threads per link for 10 seconds at each of 64, 128,
512, and 1024 wire bytes. Packet drops are allowed; crashes, cleanup failures,
frame-ownership errors, and slice-capacity violations are not.

```bash
RUN_ID=release-capacity scripts/build_combined_release.sh
sudo AFXDP_CAPACITY_CONFIRM=YES RUN_ID=server-capacity \
    scripts/run_combined_capacity_test.sh
```

The test preserves/restores hugepages and DUT channel counts, refuses existing
XDP attachments or active pktgen ownership, and writes raw per-thread, NIC,
manager, CPU, CSV, and Markdown evidence under
`logs/stage-9/<run-id>-capacity/`.

## Statistics

Verbose output emits both readable lines and JSON records. Per-port records
include RX/TX packets and bytes, userspace and kernel drops, invalid
descriptors, Fill submissions, TX completions, free frames, outstanding TX,
allocator/holder/mbuf exhaustion, invalid/duplicate/wrong-slice returns,
illegal frame transitions, both copy boundaries, wait mode, and zero-copy
status. Native and ONVM NF records include packet/drop totals and current ring
depths; pool records expose holder and mbuf availability.

When IPC is enabled, a separate cross-chain record reports mode, both ring
depths and high-water marks, enqueue/dequeue packet and byte counts, ring/full
and resource failures, import drops, malformed descriptors, wrong-slice owners,
one-hop rejections, and descriptors drained during shutdown. These are not
physical port TX counters: an IPC handoff is internal to the manager.
