## Review of the new benchmark work: `c9e1251` → `9cd33c6`

Scope: only what the [latest update](https://github.com/rajmodi8905/Afxdp_path_manager/pull/1#issuecomment-7611792490) says is done:
- the 29/32-case loss/load checkpoint;
- its reporter and tests;
- the NDR/PDR controller on `review-full-evaluation`;
- the runtime-cleanup and KNI-prefix fixes.

Work still in progress (the chain sweep, copy profiling, matched baselines) is not reviewed here. Everything below is judged against our goal of an A* conference paper.

### What I verified

| Check | How | Result |
|---|---|---|
| Published points match the server's raw data | Hashed all 725 `point.json` files in the server's acquisition tree (`~/Afxdp_path_manager/bench/results/review-full-20261203/01-loss-load`) against `manifest.json` | ✅ 725/725 identical |
| Summary is reproducible | Ran `python3 analysis/review_ndrpdr.py results/review-progress` on a clean export of `9cd33c6` | ✅ `summary.csv` and `report-status.json` byte-identical |
| Tests | `python3 -m unittest discover -s tests`; `python3 -O -m unittest tests.test_review_ndrpdr` | ✅ 28/28; also passes under `-O` |
| CI on `9cd33c6` | GitHub check runs | ✅ all 4 green |
| Controller logic | Read `bench/review/ndrpdr.py` @ `fed9db8` line by line | Sound; notes below |
| Campaign state | Read-only process and CPU-pinning check on amma | Running (KNI 1024 B) under the hardware lock. I did **not** start any hardware run. |

Disclosure: one short (~1 s) hash pass ran at nice 19 pinned to CPU 3, inside the generator's 1–22 budget. It overlapped point `02174-pdr-305628-r1`, which still passed: 0.032% loss, with `generator_rate_pass` true. Nothing else was run on the host.

### What is done well

The acquisition protocol is publication-grade:
- surveys never count as results, and every reported rate is five fresh, independent 30 s runs;
- any source-side error is treated as a failure, never a pass;
- inputs are frozen and hashed, and the only allowed changes are hash-chained amendments (the teardown amendment is checked to be exactly the declared two-line fix);
- restoration is verified after every point;
- the reporter re-checks every selected point (digest, class, counts, loss vs counts, 30 s duration, five distinct repetitions, same requested rate, latency rate = declared fraction of NDR).

The scoped runtime cleanup refuses anything active, locked, symlinked or of unproven origin. The KNI-prefix follow-up tightens it rather than loosening it. The platform record (BIOS, C-states, cpufreq, IRQs on DUT cores, kernel config, NIC firmware) is published. This is the right foundation for an artifact-evaluated paper.

### The numbers: PDR (≤0.1% loss), 5 × 30 s each

| Variant | NFs | 64 B PDR Mpps | 1024 B PDR Mpps | 64 B NDR Mpps | Cores | Cycles/pkt @ 64 B PDR | p50 / p99 µs @ 50% NDR, 64 B |
|---|---:|---:|---:|---:|---:|---:|---:|
| XDP_TX (8 queues) | 0 | 26.78 | 9.33 | 3.92 | 3.1–7.8 | 962 | 261 / 543 |
| DPDK l2fwd | 0 | 16.69 | 7.88* | 9.06 | 1.0 | 204 | 9 / 12 |
| Stock OpenNetVM | 2 | **7.22** | 6.05 | 1.59 | 7.0 | 3,205 | 12 / 16 |
| FLASH, vanilla kernel | 1 | **4.39** | 4.47 | 1.79 | 2.0 | 1,535 | 26 / 65 |
| **Ours, native-only** | 2 | **4.28** | 3.80 | 2.43 | 5.0 | 3,884 | 23 / 30 |
| **Ours, ONVM-only** | 2 | **3.74** | 3.37 | 2.02 | 5.0 | 4,426 | 21 / 29 |
| KNI + recirculation | 4 logical | **0.313** | (running) | 0.126 | 5.6 | 58,866 | 910 / 1,826 |
| **Ours, O2A crossing** | 4 | **0.166** | 0.164 | 0.114 | 8.5 | 169,220 | 58 / 91 |

\* source-limited

### Findings that matter for the paper

**F1 (critical): the O2A crossing path loses packets at about 0.17 Mpps.**
- PDR is 0.164–0.166 Mpps at every frame size. The same path carried 1.89 Mpps in the overload run, so its lossless capacity is about 11× lower than its throughput.
- At 64 B, KNI's PDR (0.313 Mpps) is about **2× ours**. The README's "O2A forwards 4.5–13.8× KNI's packets" comes from the overload run, and **this checkpoint shows it does not hold** at a loss-bounded operating point.
- Even at PDR, latency is poor. In `zero_copy_ipc_o2a/64/00669` (0.166 Mpps): p50 243 µs, p99 2.26 ms, p99.9 4.59 ms, with 8.5 busy cores.
- A ceiling that doesn't depend on frame size and sits well below the path's own throughput points to a drop or stall mechanism (a periodic stall, ring or credit starvation, refill debt at the crossing), not a CPU limit.
- The O2A path is our central contribution, so this needs a root cause before the chain sweep builds on it. Suggested first step, offline from data already on the server:
  - plot loss vs offered rate from the O2A survey points;
  - read the manager's per-stage drop counters for one PDR-failing point, to find which ring or stage drops first.
  - If dropped packets per second stay roughly constant as the rate rises, it is a periodic stall; if loss grows with rate, it is a capacity or queue limit.

**F2: these numbers set how the paper must be framed.**
- At 64 B, native-only roughly matches FLASH's PDR (4.28 vs 4.39 Mpps) but uses 2.5× the cores and 2.5× the cycles per packet.
- ONVM-only reaches about half of stock OpenNetVM's PDR (3.74 vs 7.22 Mpps).
- On the latency side, our isolated paths stay at p99 ≤ 37 µs, close to stock ONVM, and well below FLASH (41–121 µs) and XDP_TX.
- The paper needs to win on compatibility, zero copy and latency, not on throughput or CPU efficiency, unless F1 and the single-queue limit are fixed first.

**F3: NDR is not a stable threshold, so "latency at x% of NDR" compares unequal loads.**
- The confirmed NDR is often far below the 5 s survey's passing rate:
  - stock ONVM 1024 B: 0.41 vs 4.79 Mpps (9%);
  - XDP_TX 64 B: 18%;
  - DPDK l2fwd 128 B: 23%;
  - our O2A: 61–72%.
- So 30 s zero-loss is set by rare, sporadic drops, not by capacity. As a result, "90% NDR" means 0.37 Mpps for stock ONVM 1024 B (6% of its PDR) but 1.45 Mpps for our native 1024 B (38% of its PDR).
- Please (a) also report latency at fixed fractions of **PDR** and at a few common absolute rates (e.g. 0.1 / 1 / 3 Mpps), and (b) present NDR as a rare-loss bound.
- The planned chain sweep already uses 50% PDR, so the two experiments should use the same reference load.

**F4: the published checkpoint drops the search history.**
- `campaign-status.json` in `results/review-progress` keeps only the selected records. Each case's `attempts` (failed groups, their rates and losses) is removed, and all 725 published points are `valid`.
- A reviewer can't see how many 30 s groups failed before each NDR was accepted, and F3 depends on exactly that.
- The attempts list is small; please publish it, with the loss of each failed run, alongside the selected points.

**F5: the "95% bootstrap CI" with n = 5 is too narrow.**
- With five runs, every bootstrap median is one of the five observed values. So the percentile band lies inside [min, max] and under-covers.
- [min, max] of 5 i.i.d. runs is the exact distribution-free interval for the median, with 93.75% coverage. Its width is no larger than what the bootstrap band could ever give.
- Since min and max are already exported, label `[minimum, maximum]` as the 93.75% interval for the median, and drop the bootstrap "95%" for n = 5. Reviewers in this area do check this.

**F6: measurement environment.** The protocol records "no background compilation/packaging", and the platform record discloses the following. Please fix these before the remaining stages, or quantify their effect:
- `cpufreq/boost=1`, `acpi-cpufreq` 1.5–3.0 GHz, and C2 (400 µs exit latency) enabled;
- no `isolcpus`/`nohz_full` recorded;
- megasas storage IRQs landing on DUT CPUs.

During acquisition the DUT host also runs:
- an Open WebUI server on `0.0.0.0:8080`;
- a GNOME session;
- an interactive coding-agent session under the `raj.modi` account.

FLASH and NFVnice report fixed frequency with turbo and C-states off. Matching that (or at least recording the kernel command line, the governor at measurement time, and that these services were idle) removes an easy reviewer objection, and may also reduce the sporadic loss behind F3.

**F7: the README still shows only the overload table.**
- The checkpoint supersedes the overload-based conclusions: at minimum the KNI comparison (F1) and the "fixed-load stress" framing.
- Even while the campaign is partial, add a short "Loss-bounded results (checkpoint, 29/32 cases)" table to the README, and remove or qualify the 4.5–13.8× claim.

### Smaller notes
- The KNI timing-gate retry is handled correctly: the failed attempt is kept, restoration and hashes are rechecked, and nothing in the protocol changed.
- Runtime cleanup reclaimed about 26.5 GB from 2,822 leaked EAL directories (2,578 + 244). That is worth a one-line root-cause note: why did earlier points leave them behind?
- Double-blind hygiene still applies: `platform.json` and the point files carry the hostname, device paths and user paths, so the artifact copy will need anonymizing.

### Summary
The controller, the 29-case checkpoint and the reporter are solid and verifiably reproduced. The 725 points match the raw data, and the reporter reproduces its summary exactly. **F1 is the priority for the paper:** the crossing path loses packets at about 0.17 Mpps, roughly half of KNI's PDR. F3–F5 are methodology fixes that cost little now and save us at review time. F6 and F7 are cleanup to apply before the next stages and the final write-up.

Thanks for the careful work, @HarshDhru23.
