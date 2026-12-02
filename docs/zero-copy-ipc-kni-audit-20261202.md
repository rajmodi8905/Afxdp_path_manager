# Zero-copy IPC versus KNI: methodology audit, 2 December 2026

**Historical pre-campaign audit.** The gaps below were subsequently addressed
by the completed [48-run zero-copy manager campaign](../bench/published/zero-copy-2026-12-02/README.md).
Its 12 IPC/KNI pairs and standalone native/ONVM reruns passed independent
verification. The verdict and pending counts below describe the earlier
evidence available when this audit was performed, not the final campaign.

Only the zero-copy implementation and its comparison with KNI are assessed here. Copy-based IPC measurements are excluded. This was a read-only source/result audit: no hardware tests, kernel changes, installations, branch changes or datapath edits were performed.

## Verdict

**The saved results do not yet provide a final-methodology, matched zero-copy IPC versus KNI comparison.** There are 12 qualifying ONVM-only zero-copy measurements, 13 diagnostic zero-copy IPC stress runs, and 12 historical final-methodology KNI measurements. Completed matched final pairs: **0/12**. A fresh paired acquisition needs 24 final runs: two implementations × four sizes × three repetitions.

The current workspace is `cross-chain-communication` at `cc8b53a42e5f5bb550fe3cca6cc2344d11f440dc`. The implemented zero-copy version is in the separate, detached checkout `/home/raj.modi/zc_bench` at `be49d2e4dc75ae4f81c9fae53ecd123c04c1b728`. The workspace branch does not contain those implementation commits. The implementation checkout reports `T dpdk` because its DPDK directory is linked; the result metadata records executable and generator hashes. Freeze/archive the actual source and dependency tree before a new acquisition rather than treating the working-tree label as sufficient provenance.

## Architecture actually implemented in the zero-copy checkout

- Combined-mode UMEM is allocated in a DPDK memzone, visible to stock ONVM secondary processes.
- Each UMEM frame has a permanent pinned external-buffer mbuf. Per-slice pools allocate and reclaim frames.
- A2O presents the original frame as its associated mbuf. O2A derives the native descriptor from the mbuf's own frame, instead of allocating and copying a new payload.
- IPC still uses metadata descriptors; the older design document's proposal to remove the descriptor pool is not the literal final implementation.
- Port 1 ingress/egress also use the original UMEM frame. Completion must return it to its home pool even after transmission on the other socket.
- Packet-shape guards, frame-state accounting and shutdown conservation are part of correctness. Zero-copy bind and zero reported payload copies are evidence about the mechanism, not a throughput comparison by themselves.

Source evidence is in `/home/raj.modi/zc_bench/onvm/onvm_mgr/afxdp/`, particularly `onvm_afxdp.c`, `onvm_combined_dpdk.c`, `onvm_crosschain_ipc.c` and `onvm_afxdp_frames.c`. The implementation series is `0e71e57` (memory/pools), `6615740` (A2O), `8845aae` (O2A), `ebe6ec7` (Port 1), `18c4450` (shutdown/crash work), `be49d2e` (remove former payload-copy helpers). Prototype mechanism evidence is under `tests/zc_proof/`; it must remain distinguished from full-manager performance evidence.

## Saved measurements

| Evidence | What was actually tested | Methodology assessment |
|---|---|---|
| `/home/raj.modi/zc_bench/bench/results/zc-ab/zc-{64,128,512,1024}-r{1,2,3}/` | Port 1 → two ONVM NFs → Port 1; cross-chain IPC disabled | 12/12 pass the recorded 30-second, five-second-warmup, 11-queue/56-flow sequenced-generator, no-PAUSE, integrity, source and cleanup checks. Useful ONVM-only results; **not IPC versus KNI results**. |
| `/home/raj.modi/zc_bench/logs/stage-9/ipcab-zc-*-capacity/` and `ipcab2-zc-*-capacity/` | Bidirectional zero-copy IPC, 64/1024 bytes, three repetitions per size in each series | 12 diagnostic runs, 20 seconds each, Linux kernel pktgen, four generator threads per link. Not the final acquisition method. |
| `/home/raj.modi/zc_bench/logs/stage-9/ipclow-zc-60-capacity/` | One lower-offer bidirectional diagnostic, 64 bytes | One additional 20-second diagnostic; not a paper repetition. |
| `/home/raj.modi/Afxdp_path_manager/bench/results/capacity-nopause-20261201/final/kni_physical_recirculation/` | DPDK/KNI logical NFs → Linux → physical recirculation → native NFs; four logical NF hops | 12 historical final-methodology measurements across four sizes. They have no matching zero-copy IPC final points. |

The ONVM-only metrics are retained separately in `bench/results/ipc-kni-audit-20261202/onvm-only-context.csv`. All 12 passed the audited recorded checks, but the 512-byte group includes one observed out-of-order packet. Passing integrity checks does not mean zero loss or guaranteed ordering.

## Why the IPC stress runs cannot be put beside the final KNI numbers

1. **Different route workload.** The saved IPC config is `mode=bidir`, `a2o_after_native=0`, `a2o_target_service=2`, `o2a_after_service=1`, `o2a_target_native=1`. A2O therefore executes native NF0 then ONVM service2; O2A executes ONVM service1 then native NF1. These are **two NF hops per packet**, despite four configured NF instances. KNI executes four logical hops per delivered packet.
2. **Different measurement source.** These are kernel-pktgen tests with `NO_TIMESTAMP`. They lack the final generator's per-flow receive identity bitmaps, validated final hop/path/MAC counts and sampled end-to-end latency. The IPC logs' controlled `benchmark_handoff_packets` counters stay zero, while aggregate IPC counters advance; the stress traffic is not the reserved sequenced benchmark workload.
3. **Different duration and matrix.** The IPC stress phases last 20 seconds and cover only 64/1024 bytes. The final protocol requires 30 seconds after a five-second continuous warmup, all four sizes, and three independent repetitions.
4. **Different throughput/accounting scope.** IPC stress CSVs report manager RX/TX and internal handoff rates, not independently sequence-validated final delivery. Their bit rates use AF_XDP descriptor bytes excluding FCS/preamble/IFG; paper wire Gb/s uses `(frame bytes including FCS + 20) × 8 × packets/s`. These units and counts cannot be silently mixed.
5. **CPU isolation is not matched.** `ipcab2-zc-60-r1-capacity/manager.stdout` declares manager core23, while `frame-64/pktgen-23.configured` shows generator work on CPU23. Manager and generator core sets overlap. The final comparison must use disjoint, recorded allocations and equal DUT accounting budgets.
6. **No demonstrated common source/collector qualification or no-PAUSE acquisition for these IPC runs.** Their successful stress-gate exit is useful diagnostic evidence, but it does not substitute for the final generator-rate, collector-capacity, flow-control and transactional-restoration gates.

The observed IPC mechanism is consistently `zero-copy`, and its reported payload-copy counters are zero. That supports keeping the runs as mechanism/stress evidence; it does not repair the comparison mismatches above.

## Required paired benchmark

### Primary comparison supported by the existing KNI direction

Use the same logical **O2A four-hop route** for both implementations:

```text
Zero-copy: generator Port1 → XSK1 → ONVM NF1 → ONVM NF2
           → zero-copy O2A → native NF0 → native NF1 → XSK0 → final collector

KNI:       generator Port1 → DPDK logical NF1 → DPDK logical NF2
           → KNI → Linux → physical NIC recirculation
           → native NF0 → native NF1 → final collector
```

For zero-copy IPC use `mode=o2a`, `o2a_after_service=2`, `o2a_target_native=0`; two native and two ONVM NFs must be enabled. Validate exactly four hops on every delivered packet. KNI's first two logical NFs run inside its benchmark loop rather than as the same ONVM secondary processes; disclose that implementation difference. This is an end-to-end architecture comparison, not a measurement of the handoff primitive alone. KNI includes Linux and an additional physical NIC traversal; do not call the result isolated KNI overhead.

The KNI baseline currently measures the O2A direction. A2O and simultaneous bidirectional zero-copy tests may be reported separately, but require a direction-matched KNI path before claiming an A2O/bidirectional KNI speedup. A four-hop A2O route would cross after native NF1 into ONVM service1. Merely enabling both modes with the diagnostic two-hop settings is insufficient.

### Acquisition contract

- Sizes **64, 128, 512, 1024 Ethernet bytes including FCS**, **three independent 30-second repetitions** per implementation/size, each after a **five-second continuous warmup**.
- One DUT RX queue per port for both implementations. Keep and record ring/frame/batch sizes, zero-copy bind mode, NIC ring/coalescing settings, CPU topology, NF work and build mode.
- Use the custom sequenced DPDK generator/collector, 56 independently sequenced flows, identical source settings for each paired case, and the same requested offered rate for both implementations at a size. First qualify the source and collector on both paths; choose a common attainable rate and retain actual offered rate, censoring and loss. Do not use manager TX counters as final receive throughput.
- Full combined IPC needs eight packet-processing cores plus its control core in the existing topology. A concrete common-budget option is DUT CPUs23–31, controller CPU0, generator CPUs1–22 with ten TX and ten RX workers plus its master. This is a proposed, **unexecuted** allocation; preflight must verify all process/thread/IRQ affinities and no overlap. Both implementations must be rerun with the same declared budget and source configuration. The previous seven-variant campaign's eight-core/11-generator-queue setup is not silently reused as an identical experiment.
- Disable and verify Ethernet PAUSE on the four benchmark ports, confirm zero measured PAUSE deltas, and preserve physical NIC accounting. KNI's recirculation transitions must be accounted separately from unique offered/final-delivered sequences.
- Require correct per-flow packet identities, path IDs, exactly four NF hops, MACs and timestamps; no duplicates/malformed traffic or source/collector failures. Retain valid DUT loss and explicitly flag reordering. Reconcile NF/IPC/KNI counters with the controlled workload while accounting separately for warmup and background traffic.
- For zero-copy IPC, additionally require zero payload-copy activity, zero ownership/unsupported-mbuf errors, correct home-pool completion and shutdown frame conservation. Freeze the source, binaries, dependency trees and audit scripts; retain the mechanism's pointer-identity/copy-audit evidence separately from performance counters.
- Collect offered/final-delivered Mpps, wire Gb/s, loss, latency p50/p95/p99/p99.9, DUT CPU residency, cycles/cache misses per delivered packet and context switches. Show three-run medians and observed ranges, with loss next to delivered-packet latency.
- Hold the shared hardware lock, stop only owned processes, restore NIC/XDP/IRQ/flow-control/CPU/hugepage state, and verify restoration after each point. No packages or kernel patches are required by this audit.

### Harness work that must precede acquisition

`bench/paper/run_point.py` currently exposes only the seven non-IPC variants; direct IPC is explicitly excluded. `bench/manager/crosschain/audit.py` still expects the former representation-boundary counters and exact zero-loss smoke-test counts. It cannot validate the new zero-copy lossy capacity route unchanged. The generator, common runner, audit and CPU/IRQ plan must be connected to a dedicated zero-copy O2A variant with the four-hop contract above, while retaining KNI's physical recirculation validation. A strict low-rate end-to-end qualification should pass before scheduling final runs.

Do not run `bench/run.py` with its low-rate defaults and label its output final capacity evidence. Freeze the intended implementation checkout first; the branch in the current workspace and the tested zero-copy checkout differ.

## Audit artifacts and progress

- Machine-readable audit, source/result hashes and run inventory: `/home/raj.modi/Afxdp_path_manager/bench/results/ipc-kni-audit-20261202/audit.json`.
- Zero-copy ONVM-only context table: `/home/raj.modi/Afxdp_path_manager/bench/results/ipc-kni-audit-20261202/onvm-only-context.csv`.
- Reproducible read-only auditor: `bench/analysis/audit_zero_copy_ipc.py`.
- Separate progress ledger: `bench/IPC_KNI_PROGRESS.md`.

No new benchmark was scheduled during this audit. The evidence is preserved and the remaining paired measurements are explicitly pending.
