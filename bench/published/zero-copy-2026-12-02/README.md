# Verified zero-copy manager results — 2 December 2026

**48 final runs, 16 size cases and 12 matched IPC/KNI pairs completed and independently verified.** The tested manager is implementation `be49d2e4dc75ae4f81c9fae53ecd123c04c1b728` from the separate `/home/raj.modi/zc_bench` checkout. This snapshot does not merge its implementation commits into the current branch.

Frame sizes include Ethernet FCS. Each case has three independent 30-second runs after five-second continuous warmups. One DUT receive queue per tested port. Only the newer implementation was run.

Each table cell is **actual offered → forwarded Mpps**, using three-run medians. Loss is retained. These are fixed-load stress observations, not maximum zero-loss rates.

| Variant | 64 B | 128 B | 512 B | 1024 B |
|---|---:|---:|---:|---:|
| Native-only, 2 NFs | 66.995 → **4.403** | 28.471 → **4.060** | 18.051 → **4.450** | 11.973 → **4.457** |
| ONVM-only, 2 NFs | 76.177 → **3.968** | 29.149 → **3.669** | 18.084 → **3.964** | 11.973 → **3.960** |
| Zero-copy O2A IPC, 4 NF hops | 76.824 → **1.888** | 30.530 → **1.874** | 23.318 → **1.887** | 11.973 → **1.883** |
| KNI + Linux + physical recirculation, 4 logical NF hops | 76.824 → **0.137** | 30.530 → **0.309** | 23.464 → **0.351** | 11.973 → **0.418** |

Read [final-results.csv](final-results.csv) for actual offered load, loss, latency p50/p95/p99/p99.9, CPU residency, cycles/cache misses per delivered packet, context switches and observed min/max ranges. [RESULTS_REPORT.md](RESULTS_REPORT.md) is the original server report, with measurement definitions and the three explicitly retained reordering observations.

The standalone variants retain the prior eight-core DUT layouts and 11-queue sequenced generator. IPC and KNI use the same nine-core DUT budget and ten-queue source with 56 flows; requested rates match at each size, and actual rates are reported separately. IPC executes two ONVM NFs followed by two native NFs. KNI executes two inline logical NFs, Linux/KNI and extra physical recirculation, followed by two native NFs. This is a whole-architecture O2A comparison; A2O and simultaneous bidirectional performance are outside this matrix.

IPC forwards more packets at these loads, while its delivered-packet latency is higher than KNI. Latency includes generator/NIC/cable/queue effects and describes only delivered packets. The saved verification confirms raw per-flow identities and latency samples, frozen input hashes, zero-copy/ownership gates, disjoint CPU placement and final host restoration. No dependencies were installed and no kernel was patched.

## Included evidence

- `final/`: all 48 selected original point files and compact metadata summaries, generator/flow accounting, zero-copy audits, CPU/IRQ/PAUSE evidence and raw PMU counters.
- `final-results.csv`, `ipc-vs-kni.csv`, `standalone-vs-previous.csv`: final metric and comparison tables.
- `campaign-status.json`: every acquisition attempt and explicit selected independent groups; qualification/calibration are excluded from final counts.
- `verification.json`: the completed independent server audit.
- `inputs/`: protocol, resource profiles, original acquisition/binary hashes and preparation notes.
- `source-archives.json`: hashes and server paths for the tested implementation and measurement source archives.
- `evidence-sha256.txt`: original hashes of the full server acquisition; many listed files are intentionally absent here.
- `snapshot-manifest.json`: hashes of files actually present in this compact Git snapshot.

Metadata summaries retain experiment configuration, implementation and executable hashes, source commands, CPU allocations, warmup/timing, versions and the original full metadata hash. Repeated bulk NIC/host inventories stay in the raw acquisition; the summaries are explicitly named `metadata-summary.json`. All selected point files and other copied evidence retain their original bytes.

The approximately 8.1 GB full acquisition, including sequence bitmaps, raw latency samples, NIC/process logs, binaries and source archives, remains on the server at:

`/home/raj.modi/Afxdp_path_manager/bench/results/zero-copy-manager-20261202/`

The original report and manifests retain server paths. Those paths identify the full acquisition, not files bundled in this snapshot.

## Verify this snapshot without hardware

```bash
python3 bench/zerocopy/verify_snapshot.py bench/published/zero-copy-2026-12-02
```

This verifies snapshot hashes and recomputes final statistics and paired comparisons from the original selected point files. It does not repeat the raw-bitmap or live-host audit; that completed audit is recorded in `verification.json`. Do not launch the privileged acquisition or full raw-data reporter against this compact snapshot.

Harness and methodology: [../../zerocopy](../../zerocopy/README.md). Completion ledger: [../../ZERO_COPY_MANAGER_PROGRESS.md](../../ZERO_COPY_MANAGER_PROGRESS.md).
