# Combined AF_XDP Manager Implementation Status

This is the persistent hand-off/checkpoint ledger for `implementation.md`.
Update it after every material implementation or validation step. A stage is
not server-verified until its privileged gate passes. Evidence belongs under
`logs/stage-N/<run-id>/` and is intentionally ignored by Git.

## Current checkpoint

- Updated: 2026-09-20 (Asia/Kolkata)
- Repository: `/home/raj.modi/Afxdp_path_manager`
- Active stage: Stage 9 privileged verification and capacity characterization
- Code state: Stages 0-9 implemented; complete local Stage 9 build/test gate PASS
- Latest clean release-build evidence:
  `logs/stage-9/local-two-nf-final-release-20260920-release-build/`.
- User-directed two-NF native checkpoint (2026-09-20): Port 0 now uses the
  exact manager-routed topology `AF_XDP RX -> NF0 RX/TX rte_rings -> manager
  TX -> NF1 RX/TX rte_rings -> manager TX -> AF_XDP TX`. Rings carry only
  `afxdp_pkt_holder *`; payload bytes remain in their original UMEM frame.
  Admission-based backpressure, downstream-first manager draining, Fill-ring
  refill debt, and a bulk linear-simple-forward route are implemented.
- Final ownership validation PASS:
  `logs/stage-9/two-nf-final-ownership-validation-20260920-capacity/`.
  Both native NFs processed 406,016 packets with zero internal drops,
  ring-full enqueue failures, allocator/holder failures, or frame-ownership
  errors; ring high-water reached 8,191, proving saturation/backpressure.
- Final two-port, two-NF, 64-byte, 10-second release result:
  `logs/stage-9/two-nf-final-release-10s-20260920-capacity/`. Native Port 0
  transmitted 4,176,960 packets at 0.418 Mpps / 0.201 Gb/s; ONVM Port 1
  transmitted 18,177,984 at 1.821 Mpps / 0.874 Gb/s. Both chains had zero
  internal drops, but the native result remains materially slower. The
  bottleneck is the single manager-TX core servicing both native routing
  boundaries, not payload copying or one-packet bursts. Full analysis:
  `docs/two-nf-backpressure-results-20260920.md`.
- Per the user's instruction, no new 4-NF run was performed and previous
  interrupted 3/4-NF sweep data is excluded from reportable results.
- Native endpoint topology corrected on 2026-09-20. The one-NF Port 0 path is
  now `AF_XDP RX -> afxdp_holder -> simple_forward -> AF_XDP TX`; it creates
  and uses no packet-transport `rte_ring`, launches no separate native NF/TX
  threads, and performs no packet-data copy. DPDK rings are reserved for
  NF-to-NF holder handoffs. UMEM allocation/reclamation, holder management,
  NF accounting, and real-NF enqueue are burst-oriented; release builds inline
  validation-only frame transitions.
- Privileged ownership-validation overload PASS:
  `logs/stage-9/native-endpoint-direct-validation-20260920-capacity/`.
  At 1024 bytes it sustained 3.982 Mpps / 32.489 Gb/s with zero native
  pipeline drops and zero ownership errors.
- Privileged corrected four-size release saturation PASS:
  `logs/stage-9/corrected-all-sizes-20260920-capacity/`. Both ports were driven
  simultaneously for 10 seconds each at 64/128/512/1024 wire bytes, using four
  pktgen threads per link. Port 0 measured 4.949/3.708/4.247/3.969 Mpps and
  2.376/3.678/17.261/32.383 Gb/s. Port 1 measured
  1.742/1.773/1.656/1.351 Mpps and 0.836/1.759/6.728/11.025 Gb/s. Port 0 had
  zero internal drops except 30,563 AF_XDP TX drops at 128 bytes; Port 1 had
  zero manager, copy-boundary, and NF drops in every phase. All ownership
  counters remained zero, the manager exited 0, XDP attachments were removed,
  and both NICs were restored to 32 combined channels. Full methodology and
  the only reportable capacity results are in
  `docs/combined-capacity-results-20260919.md`.
- External baseline research checkpoint completed on 2026-09-20. The closest
  public one-worker/one-RXQ AF_XDP comparison is VPP same-port 64-byte
  forwarding: local Port 0 reaches 91.1% of its similarly clocked ConnectX-5
  result. A newer 4.1 GHz ConnectX-6 Dx VPP system reaches 10.598 Mpps and
  shows additional headroom. NVIDIA's official ConnectX-6 Dx DPDK numbers are
  retained only as a native-PMD/testpmd upper bound: local Port 1 is a hybrid
  AF_XDP-to-mbuf-to-AF_XDP chain and is not a pure-DPDK datapath. Sources,
  exact conditions, full-size reference results, and comparison caveats are in
  `docs/external-baseline-comparison-20260920.md`.
- Latest local evidence: `logs/stage-9/local-l2-reflection-gate-20260919/`
- Privileged simultaneous-traffic PASS:
  `logs/stage-9/server-pktgen-l2-fix-20260919-traffic/`. Both generators sent
  20,000 128-byte packets concurrently at 20,001 pps, both chain RX/TX and NF
  counters matched, both sockets reported zero-copy, all asserted drop/error
  counters were zero, physical RX covered manager RX, and the manager exited
  cleanly. This is a correctness result at a low offered rate, not a maximum
  throughput result. The full report is
  `docs/combined-traffic-results-20260919.md`.
- Privileged attempt 1: `logs/stage-9/server-idle-20260919/` failed
  before XDP attach because the gate supplied no absolute BPF object path.
- Privileged attempt 2: `logs/stage-9/server-idle-bpf-fix-20260919/`
  proved that the manager, both native-XDP/zero-copy sockets, shared UMEM,
  native chain, and both supervised ONVM NFs start and stop cleanly. It then
  failed the idle assertion because Port 1 received 23,685 unsolicited packets.
  That run exposed and reproduced a real frame-ownership defect: kernel RX
  descriptor addresses were `frame + XDP_PACKET_HEADROOM` and were rejected as
  unaligned frame bases, exhausting Slice B. The ownership code now
  canonicalizes only frame-base and exact XDP-headroom addresses, the unit test
  exercises the real `+256` case, and the full clean build gate passes.
- User-run manual traffic observation after the frame fix: manager startup,
  both XSKs, shared UMEM, zero-copy, both ONVM NFs, and cleanup succeeded.
  Port 1 reached RX=2,261,906 and TX=2,261,900 with zero drops, zero copy
  failures, zero invalid/duplicate/wrong-slice returns, zero illegal frame
  transitions, and matching NF counts. This verifies the `+256` frame fix on
  real traffic. Port 0 remained at zero, so this is partial runtime evidence,
  not the required simultaneous two-link traffic-gate PASS.
- Privileged simultaneous-traffic attempt:
  `logs/stage-9/server-pktgen-both-20260919-traffic/` started the manager,
  both zero-copy XSKs, the native NF, and both ONVM NFs successfully. Kernel
  pktgen completed exactly 20,000 128-byte packets at 20,001 pps with zero
  errors on each generator link. The gate correctly failed because Port 0
  recorded 9,211 RX drops. NIC evidence showed only 20,049/20,055 physical RX
  packets on DUT Ports 0/1, but 12.8/46.5 million extra vport RX packets. The
  transmitted frames still carried the DUT destination MAC, so the mlx5
  embedded switch repeatedly hairpinned them back into the same vport. Both
  final AF_XDP egress paths now swap Ethernet source/destination once before
  TX, addressing the frame back to its generator. This fix builds and passes
  the local helper/mbuf tests; the subsequent privileged traffic gate passed.
- The required privileged capacity runs completed. A future session will still
  need interactive sudo for hugepage sysfs writes, hugetlbfs, XDP inspection,
  channel changes, and pktgen; no credential is stored in the repository.
- RSS follow-up audit: both DUT NICs support and currently expose 32 combined
  queues with a 256-entry Toeplitz indirection table spread over queues 0-31.
  The capacity harness deliberately reduced each DUT port to one queue because
  the manager owns only one queue-0 XSK per port. The stress generators also
  used one identical UDP five-tuple per link, so four generator TX queues would
  not create four receiver RSS flows. Multi-queue scaling requires both
  queue-aware manager changes and diversified traffic. NUMA-3 CPUs 24-31 are
  all assigned; a policy decision is required before adding parallel queue
  workers (remote cores versus shared local workers). Exact offered rates and
  the RSS assessment are in `docs/combined-capacity-results-20260919.md`.
- Existing user changes to preserve: dirty `dpdk` submodule and the original
  untracked implementation specification. No commits were created.
- No packages or libraries were installed.

## Verified server facts

- Host `amma`, kernel `6.8.0-138-generic`, x86_64, GCC 11.4.0.
- DUT Port 0: `enp129s0f0np0`, PCI `0000:81:00.0`, NUMA 3,
  `mlx5_core`, firmware `24.41.1000`, link up, 32 combined channels.
- DUT Port 1: `enp129s0f1np1`, PCI `0000:81:00.1`, NUMA 3,
  `mlx5_core`, firmware `24.41.1000`, link up, 32 combined channels.
- Generator 0: `enp193s0f0np0`, PCI `0000:c1:00.0`, NUMA 2, link up.
- Generator 1: `enp193s0f1np1`, PCI `0000:c1:00.1`, NUMA 2, link up.
- NUMA-3 CPUs: 24-31. NUMA-2 CPUs: 16-23.
- NUMA 3 currently has 1024 allocated and 1024 free 2 MiB hugepages.
- The direct links have no required DUT IPv4 configuration. The traffic gate
  uses temporary documentation-range addresses and static neighbors.
- Read-only host evidence is in
  `logs/stage-9/local-final-20260919/host-inventory/`.
- DPDK remains pinned to `e2a234488854fdeee267a2aa582aa082fce01d6e`
  (20.05); its pre-existing dirty state was not modified by this work.

## Final profile

- Port 0 native chain: `simple_forward` on `enp129s0f0np0`, queue 0.
- Port 1 ONVM chain: existing `simple_forward` service 1 then existing
  `bridge` service 2 on `enp129s0f1np1`, queue 0.
- Traffic: independent and simultaneous from `enp193s0f0np0` and
  `enp193s0f1np1`.
- DUT core list: 24-31. Generator pktgen threads: 16 and 17.
- Explicit native XDP and AF_XDP zero-copy are required.
- One registered UMEM is shared by two XSKs with a static 50/50 frame split.
- The current requested native profile has two `simple_forward` NFs on cores
  26 and 27, Port 0 AF_XDP RX on core 24, and manager TX/routing on core 25.
  Every NF owns an RX and TX DPDK `rte_ring`; AF_XDP Fill/RX/TX/Completion
  rings remain the absolute endpoints. A one-NF profile still uses the
  endpoint-direct optimization because it has no inter-NF boundary.
- Runtime cross-chain handoff and performance claims remain out of scope.

## Stage ledger

| Stage | Implementation | Local checks | Server gate | Notes |
|---|---|---|---|---|
| 0 | CODE COMPLETE | PASS | BLOCKED | Reproducible release/validation build, metadata, logs, claim ledger |
| 1 | CODE COMPLETE | PASS | BLOCKED | Pre-EAL fatal hugepage allocation, NUMA validation, bounded no-PCI EAL |
| 2 | CODE COMPLETE | PASS | BLOCKED | Manager-owned programs/maps, one UMEM plus shared XSK, explicit zero-copy |
| 3 | CODE COMPLETE | PASS | BLOCKED | Slice-safe MPMC allocators and validation frame-state machine |
| 4 | CODE COMPLETE | PASS | BLOCKED | Named native `simple_forward`, bounded headers, explicit registry |
| 5 | CODE COMPLETE | PASS | BLOCKED | Standard ONVM shared ABI, two supervised unmodified secondary NFs |
| 6 | CODE COMPLETE | PASS | BLOCKED | Exactly two bounded copies, multi-segment linearization, ownership tests |
| 7 | CODE COMPLETE | PASS | BLOCKED | Endpoint-direct Port 0 on core 24; manager 27; Port 1 28-29; ONVM NFs 30-31; joined workers and wait modes |
| 8 | CODE COMPLETE | PASS | BLOCKED | Atomic snapshots, kernel/pool/copy/error/NF JSON and human health data |
| 9 | CODE COMPLETE | PASS | PARTIAL | Simultaneous traffic gate PASS; strict idle gate still pending because of ambient Port 1 traffic |

`PARTIAL` means that the required simultaneous-traffic runtime evidence passed
but another server assertion in the stage remains unresolved. `BLOCKED` means
privileged runtime evidence is still missing; neither status means the code
build failed.

## Local validation result

The latest complete local run completed successfully on 2026-09-19:

```text
RUN_ID=local-l2-reflection-gate-20260919 STAGE=9 scripts/validate_combined.sh build
```

Passing required steps:

- combined forbidden-path source and binary-symbol check;
- packet/header helper negative tests;
- DPDK mbuf copy, bounds, multi-segment, mempool-exhaustion tests;
- frame allocator exhaustion, duplicate, wrong-slice, misalignment,
  exact XDP-headroom descriptor normalization, illegal-state, lifecycle, and
  conservation tests;
- clean `MODE=COMBINED` release build;
- separate clean `MODE=COMBINED VALIDATION=1` warning-as-error build;
- clean clang build of the BTF-bearing XDP object required by its declarative
  map definitions;
- ONVM helper and NF library builds;
- existing `simple_forward` and `bridge` NF builds;
- `bash -n scripts/*.sh` and `git diff --check`.

The sandboxed inventory copies of `ip`, `ethtool`, and `bpftool` have nonzero
exit codes because netlink/BPF access is denied in the sandbox. The same
read-only `ip`/`ethtool` inventory was repeated outside the sandbox and saved
in `host-inventory/`. `bpftool` and all runtime assertions remain part of the
root-only gates.

## Implemented safety and observability

- Both gate scripts refuse existing XDP attachments rather than replacing
  them, preserve the original hugepage count, use a private hugetlbfs and file
  prefix, stop supervised children, and verify XDP cleanup.
- The traffic gate temporarily reduces only the two DUT interfaces to one RX
  channel so queue-0 XSKs receive all test traffic, then restores the exact
  previous channel counts.
- It refuses existing test neighbors and existing pktgen ownership. Cleanup
  touches only pktgen threads 16/17 and removes only state created by the run.
- Simultaneous ping is always used. Optional kernel pktgen sends bounded
  20,000-packet, 128-byte streams at 20 kpps per link. No library is required.
- Port JSON reports packets/bytes/drops, Fill progress, TX completions, pool
  depths/exhaustion, frame-return errors, copy counts/failures, kernel XSK
  statistics, wait mode, and zero-copy status. Native and ONVM NF reports
  include readiness, packet/drop totals, and ring depths.
- The no-traffic gate now saves per-interface kernel counter snapshots and
  bounded outgoing `tcpdump` diagnostics on both generator links. This makes
  any unsolicited link traffic distinguishable from a manager accounting bug.
- Supervised NF stdout/stderr is redirected to per-parent/per-service/per-PID
  files in the evidence directory, preventing child terminal output from
  corrupting manager JSON records.
- Standard ONVM already accounts an NF packet before enqueuing it to `tx_q`;
  the compatibility manager no longer increments that NF TX counter a second
  time after dequeue.
- XSKMAP descriptors are initialized to `-1` before EAL, so an EAL startup
  failure no longer attempts an invalid map deletion on file descriptor zero.
- The exact libbpf 0.5 successful fallback from optional kernel map-BTF
  attachment is reported once as informational; all other libbpf diagnostics
  remain visible.
- libbpf debug-level ELF/relocation traces are suppressed, the first Port 1
  rate interval is initialized correctly, and supervised example NFs are
  launched with their periodic million-packet terminal dumps disabled.
- The harmless libbpf 0.5 `xdp_metadata` section warnings are also suppressed;
  real libbpf warnings and errors remain visible. The repeated `.relxdp`
  relocation lines were debug-level loader trace, not datapath failures.
- Both chains swap Ethernet source/destination exactly once at final egress.
  This is required for same-port reflection on the server's mlx5 e-switch and
  prevents a transmitted frame from being hairpinned back into its input XSK.
- The traffic gate records a pre-traffic snapshot and requires positive
  post-send deltas on both ports and both compatibility-copy directions;
  pre-existing ambient Port 1 traffic can no longer satisfy the assertion by
  itself. It also requires each manager RX delta to be no larger than the
  corresponding physical NIC RX delta, which detects embedded-switch
  recirculation even if it causes no explicit drop. A concise counter/delta
  summary is printed at completion.
- `run_combined_capacity_test.sh` requires an explicit saturation confirmation,
  a release-mode marker, clean XDP/pktgen ownership, and sufficient queues and
  NUMA-local cores. It uses eight generator threads, records per-phase manager,
  NIC, pktgen, and CPU evidence, permits packet loss, and fails on manager
  death, cleanup failure, ownership-counter changes, or a free-frame depth
  beyond either 32,768-frame slice.
- Saturation testing exposed a duplicate-frame defect in both Fill-ring paths.
  RX descriptors are now released before refill, and each call submits no more
  replacement frames than RX descriptors it consumed. Exact-capacity slice
  rings and sparse diagnostics prevent silent pool growth and log floods. A
  validation overload and two release overload sweeps passed after the fix.
- Native throughput investigation found that the old one-NF implementation
  incorrectly placed DPDK rings and separate workers at both AF_XDP endpoints.
  The corrected path invokes the NF with `afxdp_holder` metadata directly
  between AF_XDP RX and TX, retains the same UMEM address, batches free-frame
  and holder operations, and uses no native payload-copy primitive. Validation
  and release overload evidence is recorded in the current checkpoint above.

## Resume procedure

1. Read `implementation.md` and this file; preserve the dirty DPDK submodule.
2. Do not install packages.
3. The current combined manager is a release build from
   `scripts/build_combined_release.sh`. Rebuild with that wrapper before a
   capacity run; use the local validation command above when frame-state
   instrumentation is required.
4. Obtain a usable root session, then run the idle gate followed by traffic:

   ```bash
   cd /home/raj.modi/Afxdp_path_manager
   sudo RUN_ID=server-idle-l2-fix-20260919 scripts/run_combined_no_traffic_gate.sh
   sudo RUN_ID=server-pktgen-l2-fix-20260919 scripts/run_combined_traffic_gate.sh
   ```

5. If testing ping only first, use
   `sudo AFXDP_RUN_PKTGEN=0 RUN_ID=server-ping scripts/run_combined_traffic_gate.sh`.
6. For a repeated saturation sweep, run:

   ```bash
   RUN_ID=release-capacity scripts/build_combined_release.sh
   sudo AFXDP_CAPACITY_CONFIRM=YES RUN_ID=server-capacity \
       scripts/run_combined_capacity_test.sh
   ```

7. Inspect the new Stage 9 evidence. Do not mark any server gate PASS unless
   both idle modes restart cleanly and both independent chain counters are
   positive in the traffic report.
8. If both gates pass, update every stage's server gate to `PASS` and record
   the two evidence directories. If either fails, keep the first actionable
   error and fix/retest without deleting unrelated host state.
