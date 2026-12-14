# Experiments status (paper-final)

Living index of what is measured, what is prepared, and where each piece of
code lives. Updated with every change; times are UTC.

Last update: 2026-12-14 10:45 IST.

## Final campaign r3 (running on amma)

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
- ONVM-to-native crossing vs KNI detour: 3.65 vs 0.40 Mpps (7.8-9.2x across
  sizes); 6.1x per core-equivalent; 31x lower median latency at about the same
  offered rate.
- Chain length, NIC-local (matched stage, CPUs 24-31 on the NIC's NUMA node 3):
  native 4.67 -> 4.21 Mpps from 1 to 4 NFs (10%; the 1-NF chain runs its NF in
  the RX thread), ONVM 4.23 -> 4.21 (flat).
- The chain stage puts NF workers on NUMA node 1 (CPUs 8-15; `chain_plan.py`
  "NF workers on NUMA1; NIC/UMEM on NUMA3") because a 4-NF mixed chain needs 9
  cores. That costs 7-30% against NIC-local, and ONVM 4-NF chains drop to
  3.21/2.93 Mpps there. The paper takes native/ONVM scaling from the matched
  stage and uses the chain stage only for mixed chains: within -3% to +2% of a
  native chain of the same length at 64 B (1024 B: -14% at 3 NFs, else -1 to -3%).
  The generator offered 5 Mpps in those surveys, so it was not the limit.

Paper numbers come only from `paper/generated/`, written by
`paper/analysis/make_paper_data.py`, which checks every point's hash, loss
bound and offered rate against the campaign's own records
(`paper/generated/provenance.json`).

r3 has only these three stages. The zero-copy vs copy comparison
(`eval-zc.tex`, 24 cases) is not part of it: the table in the draft still
comes from the review campaign on build `341ee4b` without host isolation. It
is rerun on the final build as follow-up C1 (`copy_profiles.py
--zero-revision 033c600...`).

## Follow-up experiments (prepared, not yet run on hardware)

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

- Rerun the 20 NF-kill trials on the final build (with E6 instrumentation).
- Replace every remaining `\pending` and `\expect` in the paper; submission
  builds refuse to compile while any remain.

## Other branches

- `final-manager-release` (PR #1): the manager release and Harsh's results.
- `review-matched-baselines`: the two stock-ONVM-on-AF_XDP adapter fixes.
- `pr1-e2e-review-tooling`: end-to-end review scripts and notes.
