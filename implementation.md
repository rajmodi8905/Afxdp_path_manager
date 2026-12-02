# Combined XDP/AF_XDP Manager: Staged Implementation and Fix Plan

> **Test-topology amendment (2026-09-19):** The current DUT ports are
> `enp129s0f0np0` (native chain) and `enp129s0f1np1` (ONVM-compatible
> chain), both on NUMA node 3. Their independent traffic sources are
> `enp193s0f0np0` and `enp193s0f1np1`, respectively, on NUMA node 2.
> Correctness tests now drive both links simultaneously. This amendment
> supersedes the older same-pair directional-test wording below.
>
> **Core-plan amendment:** NUMA node 3 exposes exactly eight CPUs (24-31).
> The combined profile requires two Port 0 workers, one native NF, one
> manager/control worker, two Port 1 workers, and two external ONVM NFs.
> Therefore the approved native chain is one named `simple_forward` NF and
> the approved ONVM chain remains the two-service `simple_forward -> bridge`
> chain. This supersedes older native multi-NF wording in the staged text;
> a longer native chain is rejected rather than assigned overlapping cores.

## 1. Purpose and completion standard

This document is the coding plan for bringing the checked-out `Combined-Architecture` implementation into agreement with the claims intended for the paper. It is written for the agent that will implement and validate the system on the Linux server.

The final implementation must support, at the same time:

- a native AF_XDP NF chain on `enp129s0f0np0` (Port 0);
- a legacy openNetVM execution domain on `enp129s0f1np1` (Port 1) whose NFs continue to receive `struct rte_mbuf *` and use standard ONVM metadata and queues;
- XDP/AF_XDP, rather than a DPDK poll-mode NIC driver or the DPDK AF_XDP PMD, as the hardware-facing I/O mechanism for both ports;
- one AF_XDP UMEM registration shared by the two AF_XDP sockets;
- non-overlapping, statically assigned UMEM frame pools for the two runtime domains;
- zero payload copies inside the native AF_XDP chain, with end-to-end AF_XDP zero-copy required when the manager is launched in explicit zero-copy mode;
- exactly two compatibility-boundary payload copies for a packet that enters and leaves the ONVM chain normally;
- correct independent queueing, execution, lifecycle, and statistics for both chains;
- explicitly defined busy-wait and event-driven/poll operation;
- correct startup, idle operation, and shutdown even when no traffic is sent.

Runtime cross-chain handoff is deliberately excluded from this plan. The physical test setup uses two independent links from NUMA-node-2 generators to the NUMA-node-3 DUT ports. This is NIC-level traffic, not an in-manager cross-chain handoff. Do not add an AF_XDP-to-ONVM or ONVM-to-AF_XDP handoff API, benchmark, routing action, or paper-ready claim in these stages.

No stage is complete merely because it compiles. Each stage ends with the server test gate in Section 4, adapted with the stage-specific checks. A stage must leave the combined manager buildable and startable with both configured ports.

## 2. Current implementation gaps that this plan must close

The implementation agent should treat the following as known defects or claim gaps, not as hypotheses:

1. The combined build initializes DPDK EAL but compiles out the normal openNetVM manager control plane. It does not create the standard ONVM shared memzones, NF lifecycle queues, NF records, service-chain state, or packet pool expected by `onvm_nflib`.
2. Port 1 currently runs a hard-coded, one-element, in-process dummy `rte_mbuf` pass-through. This is not an existing openNetVM NF process or a real ONVM service chain.
3. Port 1's TX worker drains every NF TX ring directly to the NIC instead of interpreting ONVM metadata and advancing packets through the configured chain.
4. The XDP program attachment and XSKMAP update paths are ambiguous: the manager manually attaches a program but inhibits libxdp program loading and explicitly updates the manager-owned XSKMAP only when `-f` marks the object as custom.
5. The UMEM preallocation routine intended to run before `rte_eal_init()` is never called.
6. Port 0's RX path and TX path can both drain the same Completion ring.
7. Port 1's frame free ring is configured for single-consumer dequeue even though its Fill-ring refill path and mbuf-to-UMEM TX path both allocate frames.
8. Frame-pool separation is established only by initially seeding different offsets. Frame returns are not checked for alignment, global bounds, or slice membership.
9. Some Fill/TX code reserves more AF_XDP ring entries than it actually initializes or submits when frame allocation fails.
10. Port 1 has double-free paths for unsent mbufs, does not safely handle multi-segment mbufs, and lacks packet-length/tailroom/frame-size validation.
11. Port 1 chain teardown interprets queued mbufs as `afxdp_pkt_holder` objects and may call holder-pool functions on a chain with no holder pool.
12. The detached Port 1 RX thread is not joined before sockets, rings, the mbuf pool, and UMEM are destroyed.
13. The `-p` option affects only Port 0's AF_XDP RX wait. Port 0 NF/TX workers and all Port 1 workers still spin.
14. Hard-coded affinities overlap when the Port 0 chain grows, while manager/statistics/wakeup workers are not consistently pinned.
15. Only `simple_forward` is linked into the native manager build even though other native NF implementations exist.
16. Native packet-header helpers do not completely validate IPv4 IHL and transport-header bounds.
17. Statistics do not expose kernel AF_XDP drops, pool exhaustion, invalid frame returns, current pool depths, compatibility copies, or consistent per-chain snapshots.
18. Cleanup on partial initialization failures is incomplete and is not proven restart-safe.

## 3. Non-negotiable design invariants

These invariants should be documented in code and asserted in a debug/validation build.

### 3.1 Hardware and UMEM invariants

- `xsk_umem__create()` succeeds exactly once for the process.
- Port 0 uses `xsk_socket__create()` with that UMEM; Port 1 uses `xsk_socket__create_shared()` with the same UMEM handle.
- The manager explicitly owns and updates the XSKMAP attached to each port. There must be one live entry for the configured queue on each port.
- Neither combined-mode path calls `rte_eth_rx_burst()`, `rte_eth_tx_burst()`, or instantiates `net_af_xdp` through DPDK.
- A frame address is frame-size aligned, globally inside the registered UMEM, and inside the slice owned by the socket that allocates or frees it.
- Slice A and Slice B never lend frames to one another in the current system.

### 3.2 Ring ownership invariants

For each AF_XDP socket, define one owner per single-producer or single-consumer ring:

| Ring | Required owner |
|---|---|
| RX | That port's ingress worker |
| Fill | That port's ingress/refill worker |
| TX | That port's egress worker |
| Completion | That port's egress worker only |

The per-slice free-frame allocator may have multiple producers and, for Slice B, multiple consumers. Its `rte_ring` flags must match the actual concurrency model. Every enqueue/dequeue return value must be checked.

### 3.3 Packet ownership invariants

- A native packet has one UMEM frame and at most one live holder. The holder can be recycled once the TX descriptor owns the frame, but the frame returns to the allocator only after Completion-ring reclamation or an explicit drop before TX.
- An ONVM ingress UMEM frame returns to Slice B only after its payload has been copied successfully into an mbuf or the packet is dropped.
- An ONVM mbuf has exactly one owner at a time: compatibility ingress, an ONVM NF RX queue, an ONVM NF, the manager routing/egress path, or the mempool.
- The compatibility egress path allocates a Slice B frame, completes one bounded payload copy, submits the frame to the Port 1 TX ring, and frees the mbuf exactly once.
- A failed enqueue, allocation, reserve, or submit has one documented drop/retry action and one cleanup owner.

### 3.4 Claim invariants

- "Native zero-copy" means no userspace payload copy in the native chain. End-to-end zero-copy is claimed only when `XDP_ZEROCOPY` is required and the kernel reports `XDP_OPTIONS_ZEROCOPY`.
- "openNetVM-compatible" is claimed only after existing ONVM NF executables attach as secondary processes and process standard ONVM mbufs without NF source changes.
- Static partitioning is an ownership-safety mechanism under trusted manager/NF code. It is not a security-isolation boundary.
- Busy-wait and poll claims must identify exactly which manager and NF workers sleep or spin.

## 4. Common no-traffic server test gate

Run this gate after every stage. Preserve the commands, complete stdout/stderr, exit codes, `bpftool` output, thread/core map, and cleanup checks in a stage-specific log directory. Do not convert zero counters into performance claims.

### 4.1 Server constants

Use task-specific variables in the server test script:

```text
AFXDP_PORT0=enp129s0f0np0
AFXDP_PORT1=enp129s0f1np1
AFXDP_GENERATOR0=enp193s0f0np0
AFXDP_GENERATOR1=enp193s0f1np1
AFXDP_QUEUE=0
```

Each DUT port has its own physical generator peer. Drive both ingress chains simultaneously and verify their counters independently.

Do not assume the two ports' NUMA node, driver, RX-queue count, or zero-copy capability. Discover and record them with sysfs, `ethtool -i`, `ethtool -l`, `lspci`, and `lscpu`. Confirm that the two netdevs are the intended looped-back port pair.

### 4.2 Clean-start procedure

1. Record the commit, dirty-tree state, compiler, kernel, libbpf/libxdp, DPDK, NIC driver/firmware, NUMA topology, and current XDP attachments.
2. Confirm both interfaces exist, are administratively up, expose the selected RX queue, and are not owned by another test process.
3. Inspect existing XDP programs before changing anything. Detach only programs known to have been installed by an earlier run of this manager.
4. Determine the system hugepage size and NUMA node. Calculate the requirement as:
   - the 256 MiB registered UMEM;
   - the aligned userspace holder region;
   - the DPDK mbuf pool, memzones, rings, and EAL overhead;
   - a documented safety margin.
5. Allocate hugepages on the correct NUMA node. Do not rely on the README's old fixed count. Verify the allocation in `/proc/meminfo` and the relevant `/sys/devices/system/node/node*/hugepages/` files.
6. Clean and build the BPF object, ONVM libraries/NFs required by the stage, and `MODE=COMBINED`. Treat new compiler warnings in touched code as failures.
7. Start the combined manager with Port 0, Port 1, the selected queue, native XDP, explicit zero-copy where supported, verbose validation logging, and a bounded TTL. Configure a real named native chain rather than an implicit dummy chain once Stage 4 is complete.
8. Once Stage 5 is complete, start the selected existing ONVM NF processes as DPDK secondary processes unless the approved lifecycle design makes the manager launch them.
9. Send no traffic. While the system is idle, capture:
   - process and thread liveness;
   - thread names and CPU affinities;
   - XDP attachment IDs on both ports;
   - both XSKMAP identities and entries;
   - UMEM registration/share diagnostics;
   - hugepage backing from `/proc/<pid>/smaps`;
   - ONVM NF registration/readiness and chain configuration;
   - per-port, per-chain, per-pool, and error counters.
10. Require packet, byte, copy, and drop counters to remain zero. Pool-depth counters must remain stable after initialization.
11. Stop with SIGINT and with TTL in separate runs. Require all manager/NF processes and threads to exit, both XDP attachments to be removed, and no stale DPDK shared objects owned by the run to prevent an immediate second launch.
12. Repeat the complete launch/shutdown sequence at least twice. A restart failure means the stage fails.

### 4.3 Baseline acceptance for every stage

- Combined manager exits with status 0 after the planned stop.
- No crash, hang, warning flood, sanitizer finding, invalid free, leaked XDP attachment, or stale shared-memory object occurs.
- Both ports show the expected XDP program and XSKMAP entry while the manager is running.
- Logs identify one registered UMEM and one shared-UMEM socket.
- Both chain contexts are initialized and independently visible.
- The idle gate remains traffic-free; the separate traffic gate drives both independent links simultaneously and verifies both chain counters.

## 5. Staged implementation

### Stage 0 — Reproducible build, validation mode, and claim ledger

#### Implementation

1. Add a validation/debug build mode that enables assertions, frame-state checking, sanitizers that are compatible with DPDK/AF_XDP, and verbose lifecycle logs without changing release semantics.
2. Add a machine-readable build/version block printed once at startup: commit, build mode, DPDK version, libxdp/libbpf versions, frame geometry, slice geometry, ring sizes, selected ports/queues, wait mode, and core map.
3. Create an implementation claim ledger in the source documentation. Every paper-facing feature must name its code entry points and validation test.
4. Add a server test driver that performs the common gate without transmitting traffic and stores one directory per stage/run. The driver must not detach unrelated XDP programs or delete unrelated hugepage/shared-memory state.
5. Make the combined build explicit and deterministic; remove stale documentation suggesting DPDK 21.x when the checked-in submodule is DPDK 20.05 unless the project deliberately upgrades DPDK first.

#### Server test additions

- Prove a clean `MODE=COMBINED` build from the intended commit.
- Capture the initial failure modes without treating current dummy Port 1 behavior as paper-ready.
- Confirm that the test driver can launch, inspect, terminate, and immediately relaunch the manager.

#### Exit criteria

- The server test is repeatable and preserves all evidence.
- The implementation agent can point from every known gap in Section 2 to a planned stage and test.

> **User comments / decisions for Stage 0**
>
> - DPDK 20.05 must remain pinned, or upgrade is allowed: _____NO upgrade rn_______________
> - Preferred directory/name for server validation logs: ______./logs______________
> - Additional build constraints: __________________None_________________________

### Stage 1 — Deterministic early initialization and hugepage ownership

#### Implementation

1. Split argument processing into an early, non-destructive scan and normal runtime parsing. The early scan must find combined mode, both interface names, the queue, memory options, and the requested NUMA/core policy without confusing DPDK EAL argument handling.
2. Allocate the complete UMEM/holder backing mapping before `rte_eal_init()`. Record whether `MAP_HUGETLB` succeeded; decide explicitly whether normal-page fallback is permitted in release mode and whether validation mode must fail instead.
3. Bind or allocate the mapping on the correct NUMA node. If the two ports report different NUMA nodes, stop with an actionable error unless the user has approved a remote-memory policy.
4. Pass an explicit, bounded DPDK memory policy to EAL so that EAL does not consume the pages reserved for UMEM and does not probe or own the two NIC ports. Combined mode must not initialize a DPDK Ethernet device for either port.
5. Make initialization state explicit so every partial failure can be unwound in reverse order.

#### Server test additions

- Start from zero project-owned hugepages, allocate the calculated amount, and run combined mode.
- Verify in logs and `smaps` that UMEM backing was allocated before EAL and is hugepage-backed.
- Verify that DPDK has not bound or configured either Ethernet port.
- Force one insufficient-hugepage run and confirm the approved fail/fallback behavior is exact and clean.

#### Exit criteria

- UMEM pages cannot be starved by EAL initialization.
- The manager reports correct NUMA and hugepage state without relying on comments or assumptions.

> **User comments / decisions for Stage 1**
>
> - In combined release mode, should regular-page fallback be allowed, or should hugepage failure be fatal? ______Stop if hugepage allocation fails______________
> - If the two ports report different NUMA nodes, approved policy: ____NO, they must be on the same NUMA node_______

### Stage 2 — Correct XDP, shared UMEM, XSKMAP, and socket lifecycle

#### Implementation

1. Choose one XDP ownership path and use it for both default and user-supplied BPF objects. Recommended path:
   - the manager opens and attaches the selected program on each port;
   - both XSK creations use `XSK_LIBBPF_FLAGS__INHIBIT_PROG_LOAD`;
   - the manager obtains the `xsks_map` from each attached object and explicitly inserts the appropriate XSK fd at the configured queue.
2. Create the UMEM once. Create Port 0's XSK against it, then Port 1's XSK with `xsk_socket__create_shared()` and independent Fill/Completion rings.
3. Add hard validation for distinct interfaces, valid queue indices on both ports, attach-mode support on both drivers, XSKMAP presence, and map update success.
4. When zero-copy is requested, make failure fatal rather than silently falling back. Query and log `XDP_OPTIONS_ZEROCOPY` for both sockets.
5. Track each attachment, object, map, socket, and UMEM state. Cleanup order must be: stop/join workers, drain/reclaim, remove map entries, delete XSKs, delete UMEM, detach/close programs, release the backing mapping.
6. Add a validation-only syscall trace or equivalent evidence showing one UMEM registration and a shared-UMEM bind for the second socket.

#### Server test additions

- Inspect `bpftool net`, `ip -details link`, and both map objects while idle.
- Require the configured queue entry in the map belonging to the program actually attached to each interface.
- Require explicit zero-copy confirmation on both ports for the paper configuration.
- Test failure of the second socket/map update and verify complete cleanup of the first port.

#### Exit criteria

- There is unambiguous evidence of one registration, two XSKs, two per-port RX/TX ring pairs, and isolated per-socket Fill/Completion rings.
- No libxdp-created surprise program or unused manager-attached map remains.

> **User comments / decisions for Stage 2**
>
> - If one port cannot enter AF_XDP zero-copy mode, should combined startup fail? Recommended: yes for paper runs. Decision: ________Yes, it should fail____________
> - Required XDP object/section override behavior: _________Yes, override uf given__________________

### Stage 3 — Frame allocator, slice enforcement, and AF_XDP ring ownership

#### Implementation

1. Store `slice_start`, `slice_frame_count`, byte bounds, and allocator mode directly in each socket context.
2. Centralize all frame allocation/free operations. Validate frame alignment, global UMEM bounds, and socket slice membership on every return. Count and reject invalid returns.
3. Use allocator ring flags that match the real producer/consumer topology. Slice B must not use single-consumer dequeue if RX refill and TX allocation remain separate consumers.
4. Remove Completion-ring consumption from the Port 0 RX path. Each port's egress worker becomes the only Completion-ring consumer.
5. Rework Fill-ring and TX-ring submission so only initialized descriptors are submitted. Prefer allocating/collecting the actual frame batch before reserving exactly that batch size. Return every unused allocation on reservation failure.
6. Add a validation-only frame-state table with legal states such as FREE, FILL, RX, NATIVE_NF, MBUF_COPY_SOURCE, TX, and COMPLETION. Detect duplicate allocation, double return, wrong-slice return, and illegal transitions.
7. Define exhaustion behavior:
   - no free Fill frame: stop refilling, count it, and allow kernel/XSK drop counters to expose pressure;
   - no native holder or NF-ring slot: drop and return the frame exactly once;
   - no Slice B TX frame: retry according to a bounded policy or drop the mbuf exactly once;
   - no cross-slice borrowing.
8. Expose frame totals and depths so conservation can be checked while idle and during later traffic tests.

#### Server test additions

- At idle, confirm each slice begins with the expected total number of frames divided between its Fill ring and free allocator.
- Confirm no frame-state transition occurs after initialization when no traffic is sent.
- Add unit/fault-injection runs for misaligned, out-of-range, wrong-slice, duplicate-free, allocator-empty, partial-reserve, and Completion-ring cases.
- Run under AddressSanitizer/UndefinedBehaviorSanitizer where compatible; use targeted unit tests for code that cannot run under sanitizers with AF_XDP.

#### Exit criteria

- The code has one documented owner for every AF_XDP ring.
- All frame conservation and negative tests pass.
- Slice isolation is enforced by code, not only by initial seeding.

> **User comments / decisions for Stage 3**
>
> - Preferred Slice B exhaustion policy: bounded retry or immediate drop: __Immediate drop____
> - Keep the current 50/50 static split for all paper runs? _________Yes_________

### Stage 4 — Native AF_XDP NF chain completion

#### Implementation

1. Make Port 0 chain selection explicit. Do not silently fall back to a dummy or bounce path in a paper configuration when a named NF fails to load.
2. Link and register the intended native NF implementations deliberately; do not rely on source files that are absent from the build. Use deterministic explicit registration if constructor ordering complicates validation.
3. Verify the multi-NF route:
   `RX descriptor -> holder -> NF[i].rx -> handler -> NF[i].tx -> manager -> NF[i+1].rx -> ... -> AF_XDP TX`.
4. Preserve the same UMEM address across every native NF. Add a debug packet identity/trace facility that records addresses and actions without copying payload data.
5. Harden packet helpers: validate Ethernet length, IPv4 version/IHL, total header bounds, fragments as applicable, and TCP/UDP header bounds before returning pointers.
6. Make holder-pool size proportional to the frames available to the native slice or document why a larger holder pool is retained. Validate holder free-ring concurrency and return values.
7. Separate dummy test NFs from paper NFs in naming, build flags, logs, and statistics.

#### Server test additions

- Launch the approved named native chain on `enp129s0f0np0` with no traffic.
- Confirm both NF threads exist, use separate rings, have distinct non-overlapping cores, and report zero counters.
- Fault an unknown NF name and require startup to fail cleanly rather than start bounce mode.
- Run native chain unit tests using synthetic in-memory holders; these are correctness tests and do not inject NIC traffic.

#### Exit criteria

- A named multi-NF native chain initializes deterministically and has a proven no-payload-copy code path.
- Invalid packet helpers cannot read beyond the received frame length.

> **User comments / decisions for Stage 4**
>
> - Native NF sequence required for the first server validation: _____Not necessary________
> - Which native NFs besides `simple_forward` are paper-scope requirements? Right now just stick with `simple_forward`

### Stage 5 — Genuine openNetVM control plane and external NF compatibility

#### Implementation

This is the stage that converts Port 1 from an `rte_mbuf` demonstration loop into a real legacy openNetVM execution domain.

1. Reuse the existing ONVM manager structures and protocols rather than inventing look-alike rings:
   - standard shared memzones and object names;
   - `struct onvm_nf` records and lifecycle/status handling;
   - NF init/message pools and queues;
   - service-to-instance mapping and service-chain definitions;
   - the standard packet mbuf pool name and layout;
   - NF RX/TX rings discoverable by `onvm_nflib` secondary processes.
2. Refactor original ONVM initialization into backend-neutral control-plane setup and DPDK-NIC-specific setup. Combined mode calls the former and skips the latter. Do not bind either physical port to a DPDK PMD.
3. Keep the combined manager as the DPDK primary process. Existing ONVM NF executables remain secondary processes and must attach without source modification.
4. Replace `chain_dpdk`'s generic `struct afxdp_nf` rings with the standard ONVM chain/runtime state, or place a clearly defined adapter around the standard state. There must not be two competing Port 1 NF registries.
5. Add an independent Port 1 chain configuration. Do not reuse Port 0's `-C` string. Prefer the existing ONVM service-chain configuration format where practical.
6. Run the standard NF lifecycle loop in a dedicated manager control worker: registration, ready, stop, crash detection, and cleanup.
7. Define manager startup policy when expected NFs are absent: fail after a configurable readiness timeout for paper runs; optionally allow a diagnostic waiting mode.
8. Confirm that an existing NF's packet callback receives a normal `struct rte_mbuf *` and `struct onvm_pkt_meta *` exactly as it does with the original ONVM manager.

#### Server test additions

- Start the combined manager as primary and at least two existing ONVM NFs as secondary processes, with no traffic.
- Confirm each NF registers, becomes READY, finds its expected RX/TX/message rings and mbuf pool, and appears in the configured service chain.
- Stop and restart one NF while the manager remains idle; verify lifecycle cleanup and re-registration.
- Stop the manager and require all shared resources it owns to be cleaned so the same command can start again immediately.

#### Exit criteria

- Existing ONVM NF source code requires no changes to attach and become ready.
- The manager does not initialize a DPDK Ethernet port.
- Port 1 is a real configurable multi-NF ONVM chain, not an in-process dummy.

> **User comments / decisions for Stage 5**
> All the mbuf pool etc should be pre-allocated to minimize the latency (we will preallocate everything - afxdp holders on the one side and mbuf pool on the server)
> - Are separate ONVM NF processes allowed in the "only running the combined manager" server test, or must the manager launch/supervise them itself? This must be clarified because standard ONVM NFs are separate DPDK secondary processes:
There should not be any other memory zone only a single shared UMEM. RIght now we are only targetting a single NF chain (on both the ports) - hence there's no service chain conept right now. Our combined manager should still be an XDP primary process, yet it has to manage the dpdk nf chain as well. Manager must launch/supervise them. 
> - Existing ONVM NF executables and service IDs to use: _____________________
> - Desired Port 1 service-chain configuration: _____________port->manager -> NF1 -> NF2 -> .. -> manager->port_________________

### Stage 6 — Correct UMEM-to-mbuf-to-ONVM-to-UMEM packet path

#### Implementation

1. Port 1 ingress must:
   - dequeue from only Port 1's AF_XDP RX ring;
   - validate packet length;
   - allocate from the standard ONVM mbuf pool;
   - append/prepare sufficient mbuf data room;
   - copy the payload once from Slice B;
   - initialize ingress port and all required ONVM metadata;
   - enqueue through the normal ONVM first-service/service-chain routing path;
   - return the source UMEM frame to Slice B exactly once.
2. The ONVM routing worker must drain NF TX queues and interpret standard ONVM actions. `NEXT` advances through the service chain, `TONF` resolves the target service/instance, `OUT` enters the AF_XDP compatibility egress, and `DROP` frees the mbuf. Do not send every NF's output directly to the NIC.
3. Port 1 egress must:
   - handle or explicitly reject multi-segment mbufs safely;
   - reject packets larger than the usable UMEM frame size;
   - allocate a Slice B frame;
   - copy the complete payload once;
   - submit exactly the initialized TX descriptors;
   - transfer the frame to Completion ownership;
   - free the mbuf exactly once.
4. Establish one ownership contract for partial batches. A callee that consumes/frees unsent mbufs must not leave them for callers to free again. Prefer a return contract that reports consumed, submitted, and retained items explicitly.
5. Replace generic chain teardown with type-specific native-holder and ONVM-mbuf cleanup.
6. Add compatibility-copy counters for packets, bytes, failures, and direction. They are validation counters now and later provide evaluation instrumentation.

#### Server test additions

- Run unit tests with synthetic mbufs and UMEM-backed test memory for zero length, normal packets, maximum frame-sized packets, oversized packets, multi-segment mbufs, allocation failure, ring full, and partial TX reserve.
- Confirm copy counters remain zero in the no-traffic combined server run.
- Confirm queued synthetic-test mbufs and frames return to their starting pools after every success/failure case.
- Run memory-safety tools on the translation unit tests.

#### Exit criteria

- A normal Port 1 packet has exactly two payload copies and no double free.
- ONVM actions can advance through more than one NF.
- All error paths conserve mbufs and Slice B frames.

> **User comments / decisions for Stage 6**
>
> - Multi-segment mbuf policy: linearize/copy all segments, or reject with a counted drop: __________linearize__(though we won't have any packet larger then the standard mbuf size)________
> - Maximum supported packet/MTU for paper runs: ____________max packet size = 512 B or 1024 B________________

### Stage 7 — Threading, affinity, busy-wait, and poll semantics

#### Implementation

1. Replace fixed offset assumptions with a validated core-allocation plan derived from the configured core list and actual chain sizes. Refuse startup on duplicate/out-of-range cores.
2. Keep all datapath workers on the NIC/UMEM NUMA node unless an explicit override is supplied. Print the final role-to-thread-to-core map.
3. Track every created thread and join it. Remove the detached Port 1 RX lifecycle.
4. Define two user-visible modes:
   - **busy-wait:** both AF_XDP ingress workers continuously check their RX rings; manager routing/egress workers use the documented busy policy;
   - **poll/event-driven:** both AF_XDP ingress workers call `poll()` on their own XSK fd, and idle manager workers use an explicit wakeup/backoff mechanism rather than unbounded spinning.
5. Keep ONVM NF scheduling behavior separately named because it belongs to the legacy runtime. If existing ONVM sleep/wakeup support is enabled, configure and report it rather than silently equating it with AF_XDP `poll()`.
6. Use atomics or correct synchronization for shutdown state and shared counters. Signal handlers should perform only async-signal-safe work.
7. Eliminate the always-spinning "wakeup" thread if timed poll/wakeup and correct signal handling make it unnecessary.

#### Server test additions

- Run the entire no-traffic test twice in busy-wait mode and twice in poll/event-driven mode.
- Verify both XSK RX workers use the selected mode.
- Verify there are no overlapping CPU affinities across manager workers and ONVM NFs.
- Confirm the poll/event-driven run is visibly sleeping when idle using thread states and CPU accounting. Do not report the values as paper results yet.
- Send SIGINT while workers are asleep and require prompt, clean termination.

#### Exit criteria

- The implementation and future paper can state precisely which components poll, sleep, or spin.
- Chain length cannot silently create core conflicts.

> **User comments / decisions for Stage 7**
>
> - Does the paper require fully event-driven internal NF/routing workers, or only `poll()` on both AF_XDP ingress sockets plus bounded idle backoff? Recommended minimum for an idle-CPU claim: no unbounded manager-worker spinning. Decision: ________Keep both the options for now____________
> - Server core list reserved for manager and NF processes: _______Find the available cores on the current NUMA node and districute them to get maximum efficiency___________

### Stage 8 — Statistics, health reporting, and failure behavior

#### Implementation

1. Define a per-port statistics structure with consistent atomic/snapshot semantics.
2. Read AF_XDP socket/kernel statistics with `getsockopt(SOL_XDP, XDP_STATISTICS, ...)` where supported.
3. Report independently for each port:
   - RX/TX packets and bytes;
   - XSK/kernel drops and invalid descriptors;
   - Fill/RX/TX/Completion occupancy or progress;
   - free-frame count, outstanding TX count, and invalid/double/wrong-slice returns;
   - NF/manager ring drops;
   - holder and mbuf pool exhaustion;
   - compatibility-copy packet/byte counters;
   - configured wait mode and zero-copy status.
4. Report per-NF counters using the native chain's structures for Port 0 and standard ONVM structures for Port 1.
5. Make readiness explicit: manager initialized, Port 0 chain ready, Port 1 control plane ready, expected ONVM NFs ready, datapaths enabled.
6. Make every fatal startup error identify the failed resource and unwind cleanly. Do not downgrade a requested paper configuration to bounce/dummy/copy mode silently.

#### Server test additions

- Confirm all packet/copy/drop counters remain zero without traffic.
- Confirm initialized pool/ring counters are internally consistent and stable.
- Kill an ONVM NF, interrupt manager startup, fail a map update, and simulate resource allocation failures. Each case must produce one actionable error and clean restart.
- Compare final and live statistics snapshots for consistency.

#### Exit criteria

- Idle startup and shutdown are diagnosable without attaching a debugger.
- Every exhaustion and drop point needed by the paper has a counter.

> **User comments / decisions for Stage 8**
>
> - Preferred statistics output: human-readable, JSON, or both: ______both_______
> - Required readiness timeout for expected ONVM NFs: _________Default?______________

### Stage 9 — Integrated no-traffic claim-readiness test

#### Implementation

1. Add one documented paper-configuration profile containing:
   - `enp129s0f0np0` as native Port 0;
   - `enp129s0f1np1` as ONVM-compatible Port 1;
   - independent physical links from `enp193s0f0np0` and `enp193s0f1np1`, with both ingress chains exercised simultaneously;
   - queue 0 unless server discovery requires another queue;
   - explicit native XDP and AF_XDP zero-copy;
   - the chosen named native chain;
   - the chosen existing ONVM multi-NF chain;
   - the approved core/NUMA/hugepage configuration.
2. Add a single orchestration procedure that performs clean hugepage setup, clean build, manager launch, ONVM NF readiness, inspection, clean stop, and artifact capture.
3. Add a static forbidden-path check for the combined build: no DPDK Ethernet RX/TX calls and no DPDK AF_XDP PMD configuration.
4. Add a claim verification report generated from the run. It must mark cross-runtime handoff as absent/future and must not include throughput, latency, CPU, loss, or scalability conclusions.
5. Reconcile README and comments with the verified code. Remove or relabel stale sample performance numbers, incorrect `-N` semantics, hard-coded old core maps, claims that all threads are pinned, and claims that the dummy Port 1 chain is openNetVM-compatible.

#### Final server test

Run the common gate from a clean machine state in both wait modes. During the run, require:

- one combined manager primary process;
- the approved existing ONVM secondary NF processes;
- two attached XDP program instances, one per port;
- one registered UMEM shared by two XSKs;
- Slice A owned only by Port 0 and Slice B owned only by Port 1;
- a ready named native chain and a ready ONVM multi-NF chain;
- stable zero packet/copy/drop/error counters because no traffic is sent;
- unique core assignments and expected idle thread states;
- clean teardown and immediate successful restart.

#### Exit criteria

The implementation is ready for simultaneous two-link traffic-based correctness tests and later evaluation only when all of the following claims are supported:

- one XDP-controlled manager concurrently hosts the two execution domains;
- both NIC ports are hardware-facing through XDP/AF_XDP;
- a single registered UMEM is shared by both sockets;
- static slice boundaries are enforced and observable;
- the native chain carries UMEM-backed packets without payload copies;
- existing openNetVM NFs attach without source modification and receive standard mbufs;
- the compatibility layer has two explicit, bounded copy boundaries;
- the chains have independent queues, workers, lifecycle state, and statistics;
- the implemented busy-wait and poll/event-driven behaviors match their documentation;
- runtime cross-chain handoff remains explicitly unimplemented and out of scope; both external NIC links may carry traffic concurrently without an in-manager handoff.

> **User comments / decisions for Stage 9**
>
> - Approved native chain for the final idle test: __________Yes_________________
> - Approved ONVM chain for the final idle test: _____________Yes________________
> - Additional paper claims that must be included in this gate: ________None______

## 6. Recommended commit and review discipline

- Use one reviewable commit per stage or per independently testable substage.
- Do not combine ONVM compatibility work with unrelated formatting or vendored DPDK changes.
- Never edit the DPDK submodule merely to bypass a manager ownership bug unless the change is unavoidable and separately justified.
- For each commit, record: files changed, ownership invariant affected, negative tests added, server run directory, and remaining claim gaps.
- Do not advance to performance testing while any allocator, ring ownership, mbuf lifetime, XDP lifecycle, or shutdown issue remains.
- Do not describe a stage as traffic-correct based only on the absence of traffic. After Stage 9, the simultaneous two-link correctness gate must precede research evaluation.

## 7. Deferred work and explicit non-goals

The following are not part of this implementation plan:

- runtime cross-chain packet handoff;
- zero-copy ONVM compatibility;
- dynamic redistribution or borrowing between UMEM slices;
- NFVnice-style scheduling, backpressure, or dynamic CPU allocation;
- performance, latency, loss, scalability, or interference evaluation;
- paper drafting.

They must not be introduced indirectly while closing the current correctness and compatibility gaps.
