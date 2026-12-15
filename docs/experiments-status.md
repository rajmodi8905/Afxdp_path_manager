# Experiments status (paper-final)

Living index of what is measured, what is prepared, and where each piece of
code lives. Updated with every change; times are IST.

Last update: 2026-12-15 11:20 IST.

## Final campaign r3 (complete)

- systemd unit `pr1-paper-final`, harness commit `033c600`, results in
  `~/Afxdp_path_manager/bench/results/paper-final-r3-20261212` on amma.
- Host isolation on for the whole run (turbo off, other processes on CPU 0).

| Stage | Cases | Status | Used by |
|---|---:|---|---|
| matched (ONVM vs stock ONVM) | 32 | complete | `sections/eval-matched.tex` |
| loss-load (native vs FLASH, crossing vs KNI, all systems) | 32 | complete 2026-12-14 00:23 IST | `eval-flash.tex`, `eval-crossing.tex` |
| chains (1-4 NFs) | 22 | complete 2026-12-14 05:36 IST | `eval-chains.tex` (mixed chains only) |

r3 finished 2026-12-14 05:36 IST; host isolation was restored and the root
grant expired at 06:10 IST. Times here are IST.

Headline results (PDR at <=0.1% loss, 64 B unless noted):

- Native 2-NF chain vs vanilla FLASH 1 NF: 3.95 vs 4.05 Mpps (2-4% below at
  all sizes, with twice the NFs).
- ONVM 1-NF chain on XPM vs stock ONVM over DPDK 20.05's AF_XDP PMD: 4.23 vs
  0.55 Mpps (7.7x; see E2 for the PMD question).
- ONVM-to-native crossing vs KNI detour: 3.65 vs 0.40 Mpps (7.9-9.2x across
  sizes); 6.1x per core-equivalent at PDR; 31x lower median latency at about the
  same offered rate, where XPM spends 51% more cycles per packet (polling).
- Chain length, NIC-local (matched stage, CPUs 24-31 on the NIC's NUMA node 3):
  native 4.67 -> 4.21 Mpps from 1 to 4 NFs (10%; the 1-NF chain runs its NF in
  the RX thread), ONVM 4.23 -> 4.21 (flat).
- The chain stage puts NF workers on NUMA node 1 (CPUs 8-15; `chain_plan.py`
  "NF workers on NUMA1; NIC/UMEM on NUMA3") because a 4-NF mixed chain needs 9
  cores. That costs 7-30% against NIC-local, and ONVM 4-NF chains drop to
  3.21/2.93 Mpps there. The paper takes native/ONVM scaling from the matched
  stage and uses the chain stage only for mixed chains: within -4% to +2% of a
  native chain of the same length at 64 B (1024 B: -14% at 3 NFs, else -1 to -3%).
  The generator offered 5 Mpps in those surveys, so it was not the limit.

Paper numbers come only from `paper/generated/`, written by
`paper/analysis/make_paper_data.py`, which checks every point's hash, loss
bound and offered rate against the campaign's own records
(`paper/generated/provenance.json`).

r3 has only these three stages. The zero-copy vs copy comparison
(`eval-zc.tex`) ran afterwards as follow-up C1 on the final build.

## Follow-up runs on amma (`pr1-followups`, started 2026-12-14 10:32 IST)

Unit `pr1-followups` runs the steps of `review/followups/steps.txt`
(tooling branch) one at a time under host isolation; results in
`~/Afxdp_path_manager/bench/results/paper-followups-20261214` on amma,
step log in its `sequence.tsv`. Builds: `experiments-final` at `91f0da2`
(release manager b2b8ae29, profiling manager 07751a0a).

| Step | What | Status | Paper |
|---|---|---|---|
| C1 | zero copy (033c600) vs copy (cc8b53a), ONVM 2-NF, 1 and 8 Mpps | complete 13:43 IST, 252/252 points valid | `eval-zc.tex` filled; `generated/copy.tex`, `copy-provenance.json` |
| E1 | copying crossing, O2A | complete 16:35 IST, all four sizes confirmed | `eval-crossing.tex`, Fig. 4 (dashed), abstract, conclusion |
| E2 | stock ONVM, fixed AF_XDP PMD, 8 cases | 4/8 cases (1-2 NFs: 4.00-4.07 Mpps); stopped at 3 NFs/64 B on a late collector window (integrity check), resumes in phase 2 | pending |
| E6 | NF-kill series with timeline | done 17:51 IST: 20/20 trials, 0 crashes, 20 restarts, 20 clean audits, outage 2.02-2.06 s; reaction, reclaim (0.8 ms) and respawn (52 ms to the new NF's start) measured; ~2 s are two 1 s handshake polls in the OpenNetVM NF library | eval-failure updated |
| E5 | real ONVM NFs, correctness | phase-1 step exited 64 at 17:51 IST (signature check broken by the en_IN locale; fixed in experiments-final 4bd6d20); rerun as `e5r` in phase 3 with LC_ALL=C | pending |
| E3 | demand profile, then T1 spin W = 0-400 ns | done 23:01 IST 14 Dec (see E3 model test row) | eval-model.tex |
| E1z | zero-copy O2A on the E1 build | done 00:17 IST 15 Dec; 64 and 1024 B confirmed; same-build check passed on 120 points (identical manager b2b8ae29, NF and generator hashes) | eval-crossing.tex: same-build ratio 1.48x at 1024 B; at 64 B copying is 3.0% faster; abstract and conclusion now say "with 1024-byte frames" |
| e2r (phase 2) | resume E2 after the stop | done 01:27 IST; all 8 cases: fixed PMD 3.91-4.07 Mpps | eval-matched.tex |
| e2old (phase 2) | unfixed PMD, same period as E2 (review of 14 Dec) | done 03:21 IST; 0.54-0.62 Mpps | eval-matched.tex: XPM 6.7-7.8x the shipped PMD in the same period |
| e5r (phase 3) | E5 rerun after phases 1-2 stop | failed 03:23 IST at manager start: run without BENCH_ZERO_COPY_O2A=1, so the EAL master ran on CPU 23 (NUMA 2, no hugepages) and the first chain ring could not be allocated; harness mistake, not XPM. Rerun as e5r2 10:19 IST with the zero-copy settings: PASS, 1000 sent in 8 flows, 750/750 delivered AES-256-CTR-exact, 250 signature packets dropped | design.tex (pending note replaced) |
| E3 model test | done 23:01 IST 14 Dec. Predictions registered first (93d1cea); outcome 4e38203. H1 (model as designed, 10%-load demands) and H2 rejected; H3 (calibrated at W=0, 90%-load NF demand) within 3.1% at W=100-400. Model as designed under-predicts capacity 1.6-7.5x (busy-polling demand falls with load) | done | eval-model.tex rewritten; abstract/intro/conclusion/discussion claims narrowed |
| e2xpm (phase 4) | XPM's ONVM chains in the same period as e2r/e2old | done 04:55 IST; 4.12-4.23 Mpps; same-epoch check passed (build, generator, config) | eval-matched.tex: XPM 1.03-1.06x the fixed PMD, same cores, 52-57% fewer LLC misses per packet |
| e1c (phase 4) | copy vs transfer at 1.2 Mpps, 64/1024 B, 5 alternating runs | done 05:11 IST; 20/20 runs, same binaries | Table 1 bottom: at 1024 B transfer -48% LLC misses, -32% p50, -18% p99, cycles equal |
| e6r (phase 4) | NF-kill series with signal times kept and a 10 ms receive series | done 05:27 IST; 20 trials, 0 crashes, 20 restarts, but t04 (O2A, SIGKILL simple_forward) leaked 32 frames: the NF died holding a dequeued burst, which stop_nf does not reclaim. XPM bug; fix and rerun E6r only | failure section waits for the fix |
| e6r2 (phase 5) | the 20 NF-kill trials on the frame-recovery build (`e6-owner-reclaim` 43ab24b) | done 11:07 IST; 0 crashes, 20 restarts, 20/20 frame audits clean, all trials parked the other NFs; t02 (SIGKILL bridge) swept 11 frames the killed NF held; reaction 7.6 ms after the signal (median), delivery resumes 2.05 s after it | in the paper (failure section) |
| e6r2v (phase 5) | its SIGKILL trials on the validation build | ran no trials: every benchmark run script refuses a validation manager build by design | not used |
| e2xpm2 (phase 5) | XPM's ONVM chains on the recovery build, regression check against e2xpm | stopped at setup in all 3 attempts (root git refused the stock-ONVM checkout); nothing measured | rerun as e2xpm2r |
| e1z2 (phase 5) | zero-copy O2A crossing at 64/1024 B on the recovery build, regression check against e1z | done 12:49 IST; PDR 3.63 / 3.60 Mpps vs 3.65 / 3.57 before (-0.6% / +1.0%) | in the paper (section 6) |
| e2xpm2r (phase 6) | e2xpm2 rerun with run-local safe.directory entries | stopped at setup in both attempts (root git refused the DPDK SDK checkout, not in phase 6's list); nothing measured | rerun as phase 7 |
| e2xpm2r (phase 7) | the same rerun, also trusting the DPDK SDK checkout | done 17:02 IST; 8/8 cases, all runs valid; PDR changed -0.6% to +2.6% vs e2xpm (`paper/generated/recovery-regression.csv`) | in the paper (section 6): no throughput regression from frame recovery |

C1 result (8 Mpps offered, median of five paired runs): zero copy forwards
+38% (128 B) to +66% (1024 B) more, with 28-40% fewer cycles and 59-86% fewer
cache misses per packet. At 1 Mpps both forward everything; zero copy has
27-70% fewer cache misses per packet.

E1 result (PDR, copying crossing vs ownership transfer): 3.76 vs 3.65 Mpps at
64 B (0.97x, the 64-byte copy costs nothing measurable), 2.55 vs 3.19 at 128 B
(1.25x), 3.23 vs 3.65 at 512 B (1.13x), 2.41 vs 3.58 at 1024 B (1.48x). Same
core-equivalents (8.8-9.0); median latency at half of PDR at 1024 B 143 vs
84 us. The copying run used the experiments build; E1z re-measured transfer
on that build: 3.65 Mpps at 64 B and 3.57 at 1024 B (0.0% and -0.5% from r3),
so the same-build ratios are 0.97x and 1.48x, the same as across builds. The
64 B ranges do not overlap (copy 3.758-3.759, transfer 3.6507-3.6507 Mpps), so
the paper claims the benefit of transfer only from 128 B up.

## Follow-up experiments: code

The order and exact settings are in `docs/runbook-followups.md` on
`experiments-final`.

Each is on its own branch off `paper-final` at `6013cfa`, and all five are
merged into `experiments-final`, the branch that will be built on amma. None
has run on amma yet; they run after the campaign, one at a time, with a fresh
root grant. `experiments-final` passes the local Docker build check (`make
build` + `make test`) as a release build, a profiling build
(`-DAFXDP_PROFILE_DEMAND`) and a validation build, and all Python tests pass
except the five Linux-only `test_runtime_cleanup` tests that also fail on
unmodified `paper-final`.

| ID | Branch | What it measures | Switches |
|---|---|---|---|
| E1 | `e1-copy-crossing` | Same binary, crossing copies into a fresh frame instead of transferring ownership: isolates the copy | manager `AFXDP_CROSSING_COPY=1`; harness `ndrpdr.py --crossing-copy --variants zero_copy_ipc_o2a`; audit requires every hand-off copied |
| E2 | `e2-pmd-fix` | Stock ONVM with DPDK 20.05's AF_XDP PMD TX path fixed (submit before kick, reap all completions): is the 7.7x gap the old PMD? | `setup_pmd.sh fixed` or `fixed-counters`; `BENCH_ONVM_AFXDP_PMD=stock`, `fixed` or `fixed-counters`, recorded in the audit and point.json |
| E3 | `e3-model-tests` | Bottleneck model tests: per-packet spin in one native NF (T1), per-port IRQ CPU (T2), per-thread demand counters | `--nf-spin-ns/--nf-spin-index`, `--dut-af-xdp-irq-cpu/--dut-dpdk-irq-cpu`, build with `-DAFXDP_PROFILE_DEMAND`; `paper/analysis/model.py` |
| E5 | `e5-real-nfs` | Unmodified upstream openNetVM `payload_scan` -> `aes_encrypt` in the combined chain, byte-exact output check (low rate, correctness only) | `BENCH_E5_REAL_NFS=1`, `AFXDP_ONVM_NF_BINARIES` |
| E6 | `e6-kill-timeline` | NF-failure outage split into phases: exit detected, reclaim, restart, ready, first packet; 100 ms receive series | supervision JSON events in `manager.log`; `BENCH_RX_SERIES=1`; `bench/review/nfkill_timeline.py` |

Known limits found while preparing:

- E3 T2 needs a CPU layout with one free DUT CPU; in the paired O2A profile
  CPUs 23-31 are all in use.
- E5: ONVM's `firewall`, `flow_tracker` and `load_balancer` compile but wait
  for LPM / flow-table regions the XPM manager does not serve; the paper's
  definition of an unmodified NF now says so.
- E5's NFs need IPv4/UDP frames, which pointgen does not produce, so E5 is a
  correctness run, not a throughput run.
- ONVM's NF library sleeps 1 s after READY, so about 1 s of the ~2 s restart
  outage is expected to be that sleep; E6 will show it.
- E4 (kernel traffic on the same NICs during the O2A run) is not prepared; it
  needs IP configuration on the test NICs.

## Also pending after the campaign

- Rerun the 20 NF-kill trials on the final build: done (e6r2).
- Replace every remaining `\pending` and `\expect` in the paper; submission
  builds refuse to compile while any remain.

## Other branches

- `final-manager-release` (PR #1): the manager release and Harsh's results.
- `review-matched-baselines`: the two stock-ONVM-on-AF_XDP adapter fixes.
- `pr1-e2e-review-tooling`: end-to-end review scripts and notes.
