# Evaluation implementation checkpoints

This ledger is updated in the same commit as each evaluation stage. `LOCAL`
means dependency-free/static checks passed; `HARDWARE` means the acceptance
gate ran on the physical testbed. A hardware-dependent stage remains `PENDING`
until that gate is executed successfully and its result directory is recorded.

| Stage | Commit subject | Implementation | Local | Hardware | Evidence/notes |
|---:|---|---|---|---|---|
| 00 | `bench: define reproducible evaluation contract` | COMPLETE | PASS | N/A | Metadata snapshot validated at `/tmp/afxdp-stage00-metadata.json` |
| 01 | `bench: add common topology and correctness preflight` | COMPLETE | PASS | PASS | 44-check amma gate and privileged SIGINT restoration passed 2026-09-27 |
| 02 | `bench: add isolated mlx5 pktgen build` | COMPLETE | BLOCKED | PARTIAL | Isolated mlx5 DPDK build and two-port kernel fallback passed; DPDK-Pktgen link is blocked by absent Lua development headers, and installation is forbidden. Smoke evidence: `/tmp/afxdp-stage02-kernel-pktgen` |
| 03 | `bench: add sequence and hop validation packet format` | COMPLETE | PASS | N/A | C/Python wire-format tests pass; intentionally removing one of four NF hops makes the CLI correctness gate fail |
| 04 | `bench: add throughput latency and perf collectors` | COMPLETE | PASS | PASS | 10-second CPU-set perf run produced metadata, raw perf/NIC counters, and normalized CSV at `bench/results/stage04-smoke-20260928/` |
| 05 | `bench: implement single-port XDP redirect baseline` | COMPLETE | PASS | UNSUPPORTED | Same-port mlx5 devmap redirect accepted 10,000 requests but returned zero; no fallback used. Separately named `xdp_tx` passed 1,000/1,000 strict frames at `bench/results/stage05-xdptx-accepted-20260928/` |
| 06 | `bench: implement single-port DPDK l2fwd baseline` | COMPLETE | PASS | PASS | 10-second one-queue/one-worker mlx5 run returned 1,000/1,000 strict frames with zero DPDK drops at `bench/results/stage06-dpdk-pass-20260928/` |
| 07 | `bench: add native-only manager benchmark mode` | COMPLETE | PASS | PASS | 1,000/1,000 frames passed path 3 / one-hop validation; zero Port 1 workers, CPU time, counters, ONVM control/NFs, drops, and ring failures at `bench/results/stage07-native-pass-20260928/` |
| 08 | `bench: integrate stock-kernel FLASH baseline` | COMPLETE | PASS | PASS | Pinned official FLASH `5bb8c147ea2b`; stock 6.8 kernel, no `/sys/kernel/flash`, no patched-kernel route/dependency, and 1,000/1,000 one-hop frames with zero drops at `bench/results/stage08-flash-accepted-20260929/`. AF_XDP-US fails closed because the pinned experimental example crashed before returning packets. |
| 09 | `bench: add combined-manager ONVM-only benchmark mode` | COMPLETE | PASS | PASS | 1,000/1,000 frames passed path 7 / two-hop validation through supervised `simple_forward -> bridge`; Port 1 and both copies/NFs counted 1,002/1,002 including two background frames with zero drops/failures, while Port 0 had no XDP/socket/native workers/counters at `bench/results/stage09-onvm-only-20260929/` |
| 10 | `bench: add pristine OpenNetVM baseline` | COMPLETE | PASS | PASS | Pinned clean OpenNetVM `61ce33a4ca6d` / DPDK `e2a234488854`; 1,000/1,000 frames passed path 8 / two-hop validation through services 1 and 2 with zero loss, reorder, or drops at `bench/results/stage10-open-netvm-accepted-20260930/` |
| 11 | `bench: instrument cross-runtime handoff` | COMPLETE | PASS | PASS | 1,000/1,000 frames passed path 9 / four-hop validation through two ONVM NFs, one single-copy descriptor-conversion handoff, and two native NFs; each controlled counter was exactly 1,000 with zero handoff failures, while four ambient frames remained visible only in aggregate counters at `bench/results/stage11-crosschain-accepted-20261002/` |
| 12 | `bench: add four-NF heterogeneous chain benchmark` | COMPLETE | PASS | PASS | After a 500-frame non-benchmark warmup, 1,000/1,000 measured frames passed path 4 / four-hop validation with zero anomalies, loss, drops, or handoff failures; normalized throughput, end-to-end closed-loop latency, perf efficiency, copy, occupancy, and high-water artifacts are at `bench/results/stage12-b4-combined-accepted-20261002/` |
| 13 | `bench: add DPDK 20.05 KNI compatibility baseline` | COMPLETE | PASS | PASS | Pristine DPDK v20.05 KNI plus the checksummed kernel-API-only Linux 5.9-6.8 patch built for 6.8.0-138; one controlled 60-byte frame advanced the Linux KNI netdev by +1 RX packet/+60 bytes. The concurrent +1 KNI RX drop is retained for Stage 14. Module, netdev, and device node cleanup passed at `bench/results/stage13-kni-accepted-patchclean-20261002/` |
| 14 | `bench: implement KNI physical recirculation baseline` | COMPLETE | PASS | PASS | 1,000/1,000 frames traversed two DPDK NFs, KNI, Linux kernel, physical Port 0 recirculation, and two AF_XDP NFs with path 11 / four-hop validation. KNI RX, kernel redirect, transition, final, and all four NF benchmark counters were exact with zero controlled drops; cleanup restored MTU 9238 and left the management route unchanged at `bench/results/stage14-kni-nic-accepted-20261004/` |
| 15 | `bench: automate sustainable throughput search` | COMPLETE | PASS | BLOCKED | The deterministic acceptance fixture automatically found a 63% knee after the mandatory coarse sweep and 1% refinement, retained zero-loss separately, used 84-byte wire time for 64-byte frames, rejected generator shortfall, and resumed from point artifacts. No hardware capacity claim: the Stage 2 DPDK-Pktgen binary remains unavailable because Lua development headers are absent and installation is forbidden. |
| 16 | `bench: add latency-under-load experiments` | COMPLETE | PASS | BLOCKED | The deterministic point runner produced validated raw timestamp distributions at low rate and 50%/90%/99% of a sustainable knee; the driver recomputed p50/p95/p99/p99.9 and rejected rate or sequence/path/hop inconsistencies. Hardware distributions remain blocked by the unavailable Stage 2 high-rate generator; no ping or synthetic hardware claim is substituted. |
| 17 | `bench: add system efficiency experiments` | PENDING | PENDING | PENDING | |
| 18 | `bench: add reproducible paper experiment runner` | PENDING | PENDING | PENDING | |
| 19 | `bench: add deterministic result analysis` | PENDING | PENDING | N/A | |

Resume rule: verify the current branch and worktree, find the first `PENDING`
implementation row, and inspect the preceding stage commit before continuing.
Never mark a hardware gate complete from a build-only or simulated run.
