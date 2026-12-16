# P2: root cause of ingress receive-buffer unavailability (campaign `p2-ingress`)

Status: **instrumentation built and unit-tested; no hardware run yet.** Every
command marked **[root]** is for the lead, who runs all hardware steps.

## 1. Question and hypotheses

E1 (`../e1-historical/report.md`) found that in 13/13 archived O2A 2+2
threshold failures the DUT ingress mlx5 `rx_out_of_buffer` delta was about the
sequence-counted loss (median 1.02×). Every software drop counter stayed at
zero, including the socket's `rx_fill_ring_empty_descs`. The NIC receive queue
ran dry, and E1 did not measure why. Five candidate mechanisms:

| id | hypothesis | state at loss time (what the profile must show) |
|---|---|---|
| H1 | total UMEM (home-pool) exhaustion | home-pool free frames ≈ 0; refill attempts short of frames |
| H2 | delayed frame return (long residence drains the pool) | free frames falling with load, residence tail growing, frames held outside the pool ≥ half the slice; ends in H1 |
| H3 | Fill-ring starvation (refill not posted in time) | free frames available, Fill occupancy ≈ 0 or fill-empty / mlx5 `xsk_buff_alloc_err` events, large refill debt |
| H4 | kernel / NAPI servicing delay | free frames **and** Fill descriptors available throughout, yet the RQ ran dry; NAPI poll / NET_RX softirq counts on the IRQ CPU dip |
| H5 | arrival burstiness (finite RQ depth) | as H4 at mean rate, but loss tracks ms-scale arrival peaks and grows with injected bursts at the same mean rate |

The classifier (section 5) gives each loss interval one state class: H1/H2
→ `umem_exhaustion`, H3 → `fill_starvation`, H4/H5 → `kernel_servicing`.
Flags mark refill lag, RX backlog, delayed return and bursts. **A state class
is a description, not a cause.** Causal claims come only from the
one-variable interventions of phase C, whose predicted outcomes are fixed
below before any run.

## 2. What was built (branch `p2-ingress-instrumentation`)

**Manager, opt-in build `-DAFXDP_PROFILE_INGRESS`.** It follows the
`-DAFXDP_PROFILE_DEMAND` pattern and turns that profile on as well.
Files: `onvm/onvm_mgr/afxdp/onvm_afxdp_ingress_prof.{h,c}` plus hooks in
`onvm_afxdp.c`, `onvm_combined_dpdk.c` and `onvm_afxdp_frames.c`.
- *Sampler thread* (no datapath cost). It is pinned to the manager core,
  or to `AFXDP_PROFILE_INGRESS_CPU`, and wakes on an absolute
  CLOCK_MONOTONIC period (`AFXDP_PROFILE_INGRESS_PERIOD_US`, default
  1000). Per socket, port0 = Slice A and port1 = Slice B, it reads:
  home-pool free frames (`rte_mempool_avail_count`); the shared
  producer/consumer indices of FILL, RX, TX and CQ; refill debt;
  outstanding TX; the socket's cumulative counters; `XDP_STATISTICS`;
  and the cross-chain ring occupancy. Every 10 ticks it also reads the
  per-thread demand slots (iterations, busy iterations and cycles: busy
  fraction). Why a sampler: ring indices, pool counts and debt are state,
  readable from another core at any time. Only events that state cannot
  recover are counted inline.
- *Inline counters* (single-writer relaxed stores, per batch, never per
  idle packet):
  - exact RX/TX/FILL/CQ batch-size histograms, with polls and "limited"
    counts (RX/CQ returned the full budget; TX/FILL posted less than
    wanted);
  - refill attempts, requested and posted frames, and shortfall reason
    (Fill room / pool / other);
  - a log2 histogram of how long a refill debt stays open, and a log2
    histogram of the debt after each RX burst;
  - frame residence, from RX descriptor consumption to the frame's return
    to its home pool through the manager free path. It is sampled as 1 in
    16 frames by frame number (`AFXDP_INGRESS_RESIDENCE_SHIFT`) and kept as
    a log2 TSC-cycle histogram, with stamped / returned / overwritten
    counts. "Overwritten" marks frames that went home by a path the
    manager cannot see (an ONVM NF's own `rte_pktmbuf_free`), so
    `returned/stamped` is the coverage.
- *Output*, in `raw/` (the launchers set `AFXDP_PROFILE_INGRESS_DIR`):
  - `ingress-series.csv`: per socket per tick, gzip-compressed by
    `measure_point.py` after the manager stops;
  - `ingress-threads.csv`;
  - `ingress-profile.json`: configuration, clocks with a REALTIME/MONOTONIC
    pair and measured TSC Hz, sampler overruns and lateness, and all
    histograms;
  - start/stop lines in `manager.log`.
  - The binary carries the `AFXDP_PROFILE_INGRESS=1` marker; `run_point.py`
    records `profile_ingress_build`.
- *Release build unchanged*: on amma, the `.text` of every manager object
  in the default build is byte-identical to base commit `d96882ab`
  (objdump comparison).

**Intervention knobs** (compile-time, default = release object code):
- `AFXDP_FILL_REFILL_BATCH`: frames per refill attempt.
- `AFXDP_FILL_REFILL_MIN`: defer the refill until this many descriptors are
  owed.
- The existing `#ifndef` constants `AFXDP_NUM_FRAMES`,
  `AFXDP_FILL_RING_SIZE` and `AFXDP_RX_RING_SIZE`.
- Generator: `bench/generator/capacitygen` with
  `-DBENCH_GEN_MIN_BURST=N` keeps the same mean rate but sends arrivals in
  trains of N. It is unset by default.
- Do **not** lower `AFXDP_RX_BATCH_SIZE` for a refill experiment: the
  allocator and free path clamp bursts to it, and frames would leak.

**Harness.**
- `bench/common/nic_series.py`: `BENCH_NIC_SERIES=1` makes
  `measure_point.py` run it on controller CPU 0 for the measurement window.
  - Every period (default 100 ms) it records `ethtool -S` of both DUT
    ports. It keeps the device-wide buffer counters (`rx_out_of_buffer`,
    `rx_wqe_err`, `rx_buffer_passed_thres_phy`, `rx_discards_phy`,
    `rx_packets_phy`, `rx_xsk_*`, `rx_xdp_*`, `rx_cqe_*`, pause, prio
    discards) and all per-queue `rxN_*`/`chN_*`/`txN_*` counters of queue 0.
  - It also records `/proc/softirqs` NET_RX/NET_TX and the `/proc/stat`
    rows of the DUT CPUs.
  - Each read is bracketed by CLOCK_MONOTONIC before and after the
    ethtool call, which is the same clock as the manager series.
  - The first record holds the full `ethtool -S` of each port.
  - It only reads counters.
- `bench/analysis/ingress_rootcause.py`: per-run alignment and
  classification (section 5).
- `research/.../p2-ingress/sweep.py`: point list and point-by-point runner.
- `research/.../p2-ingress/summarize.py`: campaign CSV.

## 3. Builds (amma, as raj.modi, no root; `nice -n 19`, ≤ 2 jobs)

```sh
cd ~/xpm-next/p2-ingress-instrumentation            # this branch
export RTE_SDK=/tmp/afxdp-pr1-review/dpdk RTE_TARGET=x86_64-native-linuxapp-gcc ONVM_HOME=$PWD
nice -n 19 ./scripts/build.sh                       # libs, NFs, default manager
mkdir -p bin && cp onvm/onvm_mgr/build/onvm_mgr_combined bin/onvm_mgr_combined.default
# one manager per build label; flags from: python3 research/sigmetrics_revision/campaigns/p2-ingress/sweep.py plan --phase A --builds
for label in ingress ingress-frames32768 ingress-frames131072 ingress-fill4096 \
             ingress-fill16384 ingress-refillbatch32 ingress-refillmin128; do
  flags=$(python3 research/sigmetrics_revision/campaigns/p2-ingress/sweep.py plan --phase A --builds |
          python3 -c "import json,sys;print(json.load(sys.stdin)['$label'])")
  rm -rf onvm/onvm_mgr/build
  nice -n 19 make -j2 -e -C onvm/onvm_mgr MODE=COMBINED CONFIG_RTE_LIBRTE_MLX5_PMD=n \
       EXTRA_CFLAGS="-fno-strict-aliasing $flags"
  cp onvm/onvm_mgr/build/onvm_mgr_combined bin/onvm_mgr_combined.$label
done
sha256sum bin/* > bin/SHA256SUMS
# generator variants for I6 (in the root checkout's generator dir or a copy of it):
#   make -C bench/generator/capacitygen EXTRA_CFLAGS=-DBENCH_GEN_MIN_BURST=16  -> bench_capacitygen.burst16
#   make -C bench/generator/capacitygen EXTRA_CFLAGS=-DBENCH_GEN_MIN_BURST=64  -> bench_capacitygen.burst64
```

Already done in this pass: `default` and `ingress`. A compile check with
`-DAFXDP_PROFILE_INGRESS -DAFXDP_FILL_REFILL_BATCH=64 -DAFXDP_FILL_REFILL_MIN=32`
also passed. SHA-256 on amma:
`default` be822433…e889f, `ingress` 65f4333a…1e37.
**Still to verify before phase C:**
- `AFXDP_NUM_FRAMES=131072` doubles the UMEM to 512 MiB. The combined-mode
  memzone and `--socket-mem` must accommodate it; check that `manager.log`
  initializes on the first point.
- The I6 generator binaries are not built yet.

## 4. Hardware runs [root]

Frozen inputs: copy `paired.env`, `standalone.env`, `bench_capacitygen` and
`af_xdp_kern.o` from the latest NDR/PDR campaign `inputs/` (ndrpdr.py
uses `bench/results/zero-copy-manager-20261202/inputs`) into
`$INPUTS`. Use one session, with no other hardware jobs.

```sh
P=research/sigmetrics_revision/campaigns/p2-ingress
python3 "$P/sweep.py" plan --phase pilot > points-pilot.json
python3 "$P/sweep.py" run --points points-pilot.json --inputs "$INPUTS" \
     --binaries "$BINARIES" --output bench/results/p2-ingress-pilot-dry-run --dry-run
sudo python3 "$P/sweep.py" run --points points-pilot.json --inputs "$INPUTS" \
     --binaries "$BINARIES" --output bench/results/p2-ingress-pilot \
     --hardware-lock "$PAPER_HARDWARE_LOCK"
```
`PAPER_HARDWARE_LOCK` is the existing shared `bench/results/.paper-hardware.lock`
in the testbed checkout. Use the same lock path when the harness runs from an
isolated checkout. After qualification, generate phase A with `plan --phase A`
and use a new output directory. An unsuccessful pilot attempt is retained and
requires a new output directory for another qualification.

`sweep.py run` calls `bench/paper/run_point.py` per point. It uses the
NDR/PDR environment: capacity mode, two native NFs, the paired IRQ CPU 23
for O2A, and the zero-copy audit. It adds `BENCH_NIC_SERIES=1` for phases A–C, writes
`raw/p2-point.json`, and cleans DPDK runtime state like `ndrpdr.py`. It stops
at any point whose block needs a manual root step until that block is
accepted with `--accept-manual <block>`.

Each point is a 30 s measurement after a 5 s warmup, generated by the
sequenced capacity generator. **Variables change one at a time; every
block holds all other settings at the release configuration.**

| phase | content | points |
|---|---|---|
| Pilot | O2A 2+2, 64 B, 2.95 Mpps. Release, instrumented with sampler off, instrumented with the 1 ms sampler, then the same sampler with NIC polling. Repeat in reverse order. Require generator rate pass, ≤0.1% loss and the expected series artifacts. | 8 |
| A: offered-load sweep | O2A 2+2 crossing chain (`zero_copy_ipc_o2a`); 64 B: 3.00–3.85 Mpps (9 rates), 128 B: 2.95–3.50 (8), 1024 B: 2.60–3.80 (8), bracketing every archived E1 failure; 3 reps | 75 |
|  | controls `combined_manager_native_only` (two native NFs) and `combined_manager_onvm_only` (two ONVM NFs), same absolute rates (equal ingress rate), 2 reps; plus up to 3 rates per size around each control's archived PDR via `--knees` (lead fills from the paper data) | 100 (+≤36) |
| B: overhead | O2A at a rate every archived run passed and one near the knee per size (64 B: 2.95/3.65, 128 B: 2.93/3.19, 1024 B: 2.60/3.59 Mpps), 5 reps, builds interleaved per rate: default, ingress (1 ms), ingress with sampler off (`PERIOD_US=0`), ingress at 10 ms | 120 |
| C: interventions | O2A, 64 and 1024 B, at knee−0.1 / knee / knee+0.1 Mpps (knee = lowest phase-A rate with loss > 0.01% in ≥ 2 of 3 reps, passed with `--knees`), 3 reps, one block per row of the table below, each block with its own I0 baseline in the same session | 12 blocks × 18 = 216 |

Duration estimate: a capacity point needs about 1.5–2 min wall time
including DUT start and cleanup. This is an estimate; take the real figure
from the per-point logs of the first block. That gives A ≈ 5–7 h,
B ≈ 3–4 h and C ≈ 5–7 h. Phase B can run before A if the overhead question
must be settled first.

**Manual root steps.**
- I4 (NIC RQ depth):
  1. Record `ethtool -g $DUT_DPDK` into the block directory.
  2. `ethtool -G $DUT_DPDK rx <N>`.
  3. Run the block.
  4. Restore the recorded value.
  5. Record `ethtool -g` again.
  - Keep `nic.sh`/capacity steering in mind: it may record and restore
    channel state but not ring depth.
- I6: point `$INPUTS/bench_capacitygen` at the burst build for that block
  only. Restore it afterwards.
- I5: pass `--port1-rx-core` from the phase-A `manager.log` core plan.

### Interventions and predicted outcomes (fixed before running)

↓ = less loss at the same offered rate, ↑ = more, 0 = no change beyond run-to-run spread.

| block | change | H1 exhaustion | H2 delayed return | H3 fill starvation | H4 servicing | H5 burst |
|---|---|---|---|---|---|---|
| I1-umem-half / -double | `AFXDP_NUM_FRAMES` 32768 / 131072 | ↑ / ↓ | ↑ / ↓ (later onset) | 0 | 0 | 0 |
| I2-fill4096 / -fill16384 | kernel-owned frames (Fill size; RX ring ≥ Fill) | 0 or ↓ / ↑ (fewer/more frames away from pool) | as H1 | ↑ / ↓ | 0 | ↑ / ↓ only if the RQ is fed from a shallow Fill |
| I3-refill-batch32 / -min128 | finer / deferred refill | 0 | 0 | ↓ or 0 / ↑ | 0 | 0 |
| I4-rq-half / -double | mlx5 RQ depth (`ethtool -G rx`) | 0 | 0 | 0 | ↑ / ↓ | ↑ / ↓ |
| I5-irq-on-rx-poller | queue IRQ on the busy-polling Port 1 RX core instead of CPU 23 | 0 | 0 | 0 or ↑ | ↑ (strong) | 0 or ↑ |
| I6-burst16 / -burst64 | arrival trains of 16 / 64 at the same mean rate | 0 | 0 | 0 | 0 or ↑ | ↑ / ↑↑ |

Distinguishing pairs:
- H1 vs H3: I1 against I3/I2, together with free frames versus Fill
  occupancy at loss.
- H4 vs H5: I6 against I5. Under H4, loss appears with smooth arrivals,
  together with NET_RX/`ch0_poll` dips. Under H5, loss scales with
  injected trains.
- I4 helps under both H4 and H5, so it alone separates them from H1–H3.

## 5. Records and analysis

Each point directory holds the usual audited point:
- `point.json`, `metadata.json`, `raw/manager.log`, perf, NIC before/after,
  generator results;
- `raw/nic-series.jsonl`;
- `raw/ingress-series.csv.gz`, `raw/ingress-threads.csv.gz`,
  `raw/ingress-profile.json`, `raw/ingress-profile-files.json` (hashes);
- `raw/p2-point.json` (block, build, binary, cleanup).

```sh
python3 bench/analysis/ingress_rootcause.py <point> --iface $DUT_DPDK --socket port1   # O2A / ONVM-only
python3 bench/analysis/ingress_rootcause.py <point> --iface $DUT_AF_XDP --socket port0 # native-only
python3 $P/summarize.py bench/results/p2-ingress-<date>/A > p2-A.csv   # all points, one row each
```

**Alignment.** A loss interval is a pair of consecutive NIC samples whose
`rx_out_of_buffer` rose. Its window is
`[previous ethtool start, current ethtool end]`, a superset, so the
classification is conservative. Every manager sample of the ingress socket
in the window is summarised:
- minimum and mean free frames; minimum and mean Fill occupancy;
- maximum RX occupancy, refill debt and frames held outside the pool;
- an estimate of frames held by the driver: Fill size − debt − Fill
  occupancy − RX occupancy;
- the change across the window in pool shortfalls, allocator exhaustion,
  socket fill-empty and RX-ring-full counts, mlx5 `*xsk_buff_alloc_err`
  and `chN_poll`;
- the full-batch RX fraction;
- the peak 1-sample receive rate against the window median and the run
  median.

**Classes**, tested in order (thresholds are CLI options; defaults below):
1. `umem_exhaustion`: min free ≤ 256 frames, or any refill that found the
   pool short.
2. `fill_starvation`: min Fill occupancy ≤ 64, or a fill-empty or mlx5
   xsk-alloc-error increment.
3. `kernel_servicing`: otherwise.
4. `unobserved`: no manager sample in the window.

**Flags:**
- `refill_lag`: debt ≥ 1024 with frames free;
- `rx_backlog`: RX occupancy ≥ 50% of the ring, or RX ring full;
- `delayed_return`: ≥ 50% of the slice held outside the pool;
- `burst`: peak ≥ 2× the median.

**Per run:**
- class and flag totals by interval count and by dropped packets;
- loss and no-loss medians of every statistic, which show whether the
  state separates loss from no loss at all;
- residence percentiles, with log2-bucket bounds and the coverage
  `returned/stamped`;
- a Little's-law mean residence (frames held / receive rate) as a
  cross-check of the stamps.

**Campaign results:**
- phase A: per variant, size and rate, the share of `rx_out_of_buffer`
  drops in each class, against offered load;
- phase B: overhead (section 6);
- phase C: per block, loss at the three rates against its own I0 baseline
  (median of 3 reps, with min–max), compared with the predicted arrows,
  plus the shift in state distributions.

The paper claim is graded supported / partially supported / refuted /
untested in `claim_ledger.csv`.

**What would refute.**
- *The localisation.* If phase-A loss does not coincide with
  `rx_out_of_buffer` increments (sum of drops in loss intervals ≪
  sequence loss), E1's localisation does not hold for these runs.
- *A specific hypothesis.* A class predicts an intervention response. If
  ≥ 2 of that class's predicted interventions show no effect beyond
  run-to-run spread at knee and knee+0.1 for both sizes, while an
  intervention predicted "0" does move loss, the hypothesis is refuted for
  that configuration. Example: losses classified `kernel_servicing`, but
  I4 changes nothing while I1 does.
- *The diagnosis itself.* If loss intervals split across classes with no
  majority (< 60% of drops in one class) at a given size, no single
  mechanism explains the loss. Report that rather than force one.
- *Chain specificity.* If the native-only and ONVM-only controls lose
  packets in the same state at the same ingress rates, the O2A crossing is
  not specific to the mechanism.

## 6. Instrumentation overhead check (phase B)

Same session and points, builds interleaved per rate (ABCD order), 5 reps:
- Loss % at the near-knee rate per build, and `cycles_per_packet` and
  `active_core_equivalents` (`point.json`, from `perf stat` on the DUT
  CPUs) at the lossless rate.
- Report median and min–max per build, and the instrumented − default
  difference relative to the default's spread.
- Sampler off (`PERIOD_US=0`) isolates the inline counters. The 10 ms
  period isolates sampling frequency.
- Sampler interference with NAPI is a real risk: in the paired O2A profile
  the DUT queue IRQ is placed on CPU 23, the manager core, where the
  sampler runs. If 1 ms changes the near-knee loss relative to sampler-off
  or 10 ms, use the least intrusive mode that keeps the needed resolution
  for phases A and C, and state that.
- Optional: an NDR/PDR search with `bench/review/ndrpdr.py` at 64 and
  1024 B O2A for default and ingress, using an implementation tree whose
  build is the respective binary. It costs a full search per build.
- Decision rule:
  - Instrumented results are used only if the instrumented near-knee loss
    lies within the default build's min–max at both near-knee points per
    size, or the difference is reported and the conclusions are restricted
    to the instrumented configuration.
  - Cycles/packet overhead is reported, not gated.

## 7. Verified so far, untested, risks

- **Verified (no hardware).**
  - Default and instrumented builds compile without warnings on amma
    (`-Werror`).
  - The default build's `.text` is identical to base `d96882ab` for every
    manager object.
  - `scripts/test.sh` steps pass on amma, including the new hook test
    `tests/ingress_prof/main.c` (fake xsk rings: batch histograms,
    residence stamp/return/overwrite, refill shortfall classes, debt
    episodes). Its final `verify_release.py` step passes in the full
    checkout.
  - `bench/tests/run_measurement_tests.sh` passes on amma, including the
    synthetic-series tests of the classifier, NIC sampler, sweep driver
    and summary.
- **Untested.**
  - The sampler and hooks on a live socket.
  - `ethtool -S` counter names on amma's mlx5 driver, which the analysis
    matches by name and tolerates when absent.
  - Whether `ethtool -S` at 100 ms perturbs the NIC; its cost is recorded
    via the call brackets.
  - The NUM_FRAMES=131072 memory fit; the I6 generator builds; the
    `sweep.py run` non-dry-run path.
- **Risks / limits.**
  - The manager cannot see the mlx5 RQ fill level. The driver-held count
    is an estimate from ring indices.
  - Sub-millisecond bursts are invisible to 1 ms sampling; only I6 tests
    burstiness causally.
  - Residence does not cover frames freed directly by ONVM NFs (coverage
    is reported).
  - The NIC series resolution (100 ms) bounds how finely loss can be
    attributed in time.
  - ONVM NF processes are not instrumented.
