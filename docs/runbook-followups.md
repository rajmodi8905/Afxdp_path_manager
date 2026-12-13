# Follow-up runs after the final campaign

The order and exact settings for the runs that follow campaign r3. Every run
is one experiment at a time on amma, under the hardware lock, with host
isolation applied as for r3 (`host_isolation.py apply --measure 1-31
--housekeeping 0`, restored by `ExecStopPost`), as a transient systemd unit
in `afxdpbench.slice`. Results go to a new base,
`bench/results/paper-followups-<date>/`, one directory per run. Nothing here
changes the r3 results.

## 0. Preconditions

- r3 (`pr1-paper-final`) is inactive and `sequence-status.json` says
  `complete` for matched, loss-load and chains.
- Host isolation was restored (`/var/lib/pr1-final/host-isolation.json` has
  `restored: true`), no XDP program is left on the four test ports,
  irqbalance is running, the hardware lock is free.
- A fresh, time-limited root grant from the user. Nothing below runs as root
  after it expires.

## 1. Prepare (as raj.modi, no root)

| Tree | Branch / commit | Build | Used by |
|---|---|---|---|
| `bench/.build/pr1-paper-final` | `033c600` (r3 build, unchanged) | as built for r3 | C1 zero-copy side |
| `bench/.build/pr1-experiments` | `experiments-final` | release (`make build`, `make test`) + `bench/generator/capacitygen` + `examples/upstream/{payload_scan,aes_encrypt}` | C1 harness, E1, E2, E3-T1, E5, E6 |
| `bench/.build/pr1-experiments-profile` | same commit | `EXTRA_CFLAGS='-fno-strict-aliasing -DAFXDP_PROFILE_DEMAND'` | E3 demand counters only |
| `~/zc_bench_base` | `cc8b53a` (copy build, unchanged) | as built | C1 copy side |
| matched baseline `onvm_af_xdp` | unchanged | `setup_pmd.sh fixed` and `fixed-counters` (new subdirectories only; stock build untouched) | E2 |

Both new trees link `bench/results` and the baseline builds
(`open_netvm`, `flash_vanilla`, `kni_bridge`) exactly as `pr1-paper-final`
does, and must be clean (`git status --porcelain` empty) before any run:
every driver records and re-checks the commit.

## 2. Runs, in order

Times are estimates from r3's pace.

| # | What | Driver and settings | Cases | Time |
|---|---|---|---:|---:|
| C1 | Zero copy vs copy on the final build (paper Table "zc") | `copy_profiles.py --zero-root pr1-paper-final --zero-revision 033c6009ad3a14729725183be5cd322a3c6b598a --copy-root ~/zc_bench_base`, generator and `standalone.env` from r3 `01-loss-load/inputs`; `--qualify-only` first; then `report_copy_profiles.py --profiles` offline | 24 | ~3.5 h |
| E1 | Copying crossing | `ndrpdr.py --variants zero_copy_ipc_o2a --sizes 64 128 512 1024 --crossing-copy`, harness and implementation root `pr1-experiments` | 4 | ~3 h |
| E2 | Stock ONVM with the fixed AF_XDP PMD | `BENCH_ONVM_AFXDP_PMD=fixed matched_baselines.py --kinds onvm-af-xdp` (and the same with `fixed-counters` for one length-1 64 B point to read the TX counters) | 8 | ~3 h |
| E3-T1 | Spin in one native NF | `ndrpdr.py --variants combined_manager_native_only --sizes 64 --nf-spin-ns W --nf-spin-index 1`, W = 0, 100, 200, 400 ns, one campaign per W | 4 | ~2.5 h |
| E3-D | Demand counters | profiling tree; native, ONVM and O2A at 64 B, one PDR case each; then `paper/analysis/model.py predict` | 3 | ~2 h |
| E5 | Upstream payload_scan -> aes_encrypt | `BENCH_E5_REAL_NFS=1 bench/manager/combined/run.sh --duration 10 --rate-pps 100 --warmup 0`; pass = `e5-summary.json` check passes | 1 | 10 min |
| E6 | NF-kill rerun with the timeline | the 20-trial series of `paper-final-smoke` with root `pr1-experiments`, `BENCH_RX_SERIES=1`, generator from `pr1-experiments`, and `kill_realtime_ns=$(date +%s%N)` logged just before each `kill`; then `nfkill_timeline.py` | 20 | ~40 min |

E3-T2 (per-port IRQ CPU) needs a layout with a spare DUT CPU; the paired O2A
profile uses all of CPUs 23-31, so it is not scheduled. E4 (kernel traffic
on the test NICs during O2A) needs IP configuration on the test NICs and is
not scheduled; the paper states both as not measured.

## 3. After each run

- Copy status files and `point.json` files to the analysis machine (no raw
  traces), run `make_paper_data.py` (with `--copy-crossing` for E1) and the
  run's own analysis script, and commit the regenerated `paper/generated/`.
- A run that fails its qualification or audit is reported as such; it is
  only rerun if the cause is in our code, and then only that run.
- Restore check after the last run: isolation restored, no XDP on the test
  ports, irqbalance running, lock free; then revoke the root grant.
