# Follow-up runs after campaign r3 (amma)

Scripts that run follow-ups C1 and E1-E6 of `docs/runbook-followups.md`
(branch `experiments-final`) on amma, one experiment at a time.

| Script | Runs as | What it does |
|---|---|---|
| `prepare-followups.sh` | raj.modi | Worktrees `pr1-experiments` (release) and `pr1-experiments-profile` (`-DAFXDP_PROFILE_DEMAND`) at `experiments-final`; builds, tests, the rx-series generator, the E5 upstream NFs, and the E2 PMD builds (`fixed`, `fixed-counters`). |
| `launch-followups.sh` | raj.modi (sudo) | Checks the hardware is idle, applies host isolation (as r3), and starts `sequence.sh` as unit `pr1-followups`; isolation is restored when the unit stops. |
| `sequence.sh` | root | Runs the steps in `steps.txt` in order and records each in `paper-followups-20261214/sequence.tsv` (IST times, exit code). A failed step does not stop the rest; leftover XDP on a test port halts it. |
| `nfkill-e6.sh`, `smoke-e.sh` | root | E6: the 20-trial NF-kill series on the experiments build, with `BENCH_RX_SERIES=1` and a `kill_realtime_ns=` line per trial for `nfkill_timeline.py`. |
| `sequence2.sh` | root (unit `pr1-followups2`) | Waits for `pr1-followups`, re-applies isolation, resumes E2 after its integrity stop (unrecorded attempt moved aside) and runs the unfixed PMD (`e2old`) in the same period; records `e2r`/`e2old` in `sequence.tsv`. |
| `sequence3.sh` | root (unit `pr1-followups3`) | After phases 1 and 2 have fully stopped, reruns E5 (`e5r`) with `LC_ALL=C`: the phase-1 E5 step exited 64 on a locale-dependent signature check (fixed in experiments-final 4bd6d20). No host isolation for this 100 pps correctness run. |
| `sequence4.sh` | root, unit `pr1-followups4` | Phase 4 (Harsh, second round): waits for phases 1-3 to stop, applies host isolation (restored on exit), then `e2xpm` (XPM's ONVM chains, matched kind onvm, in the same period as e2r/e2old), `e1c` (copy vs transfer at 1.2 Mpps, 64/1024 B, 5 alternating runs) and `e6r`. No step starts after 21:00 IST 15 Dec; gives up if phases 1-3 still run at 16:00 IST 15 Dec. |
| `nfkill-e6r.sh` | root, from `sequence4.sh` | E6 again: trial log opened for append so the kill lines survive, kill time also in `NAME.kill.json`, 10 ms receive series. |
| `watch-seq.sh` | raj.modi (Mac) | Polls amma every 10 min and exits when a step finishes, the unit stops, or amma is unreachable for 3 h. |

Results: `~/Afxdp_path_manager/bench/results/paper-followups-20261214/` on amma.
Every step uses the r3 generator binary and configurations (same sha256),
except E6, which needs the rx-series generator built from `experiments-final`.

## Phase 5 (15 Dec): NF-death frame recovery

E6r trial t04 lost 32 frames (an NF killed with SIGKILL held a dequeued
burst). The fix is on branch `e6-owner-reclaim` (43ab24b). Phase 5 runs as
unit `pr1-followups5b` (`sequence5.sh`), under the same host isolation:

- `e6r2`: the 20 E6r trials on the fixed release build (`nfkill-e6r2.sh`,
  `smoke-r.sh`; the generator binary E6r used).
- `e6r2v`: its 10 SIGKILL trials on the fixed validation build.
- `e2xpm2`: XPM's ONVM chains (8 matched cases) on the fixed build, to compare
  with `e2xpm`.
- `e1z2`: the zero-copy O2A crossing at 64 and 1024 B with e1z's harness and
  the fixed build's manager and NFs, to compare with `e1z`.

`e5r2.sh` is the E5 rerun of 15 Dec 10:19 IST (the phase-3 E5 run omitted
`BENCH_ZERO_COPY_O2A=1`, so its EAL master ran on a NUMA node without
hugepages). `watch-phase5.sh` is the Mac-side watcher.

## Phase 6 (15 Dec, after phase 5)

Phase 5's `e6r2v` ran no trials: every benchmark run script refuses a validation manager build by design
(`AFXDP_BUILD_MODE=release` check), so the frame-recovery evidence is the release build's per-trial frame
audits and `reclaim_done` fields (e6r2: 20/20 audits clean, all trials parked, 11 frames swept in t02).
Phase 5's `e2xpm2` stopped at setup in all three attempts: `matched_baselines.py` runs `git rev-parse` in the
stock-ONVM checkout (`pr1-matched-baselines/bench/.build/onvm_af_xdp/upstream` and its `dpdk`), which root
without SUDO_UID refused. Its output directory held only `inputs/` and was moved aside as
`e2-xpm-fixed.setup-failed-1108`. `sequence6.sh` (unit `pr1-followups6`) waits for phase 5 to end and reruns
that step alone as `e2xpm2r`, with run-local `safe.directory` entries for exactly the checkouts it reads.
`watch-rows.sh N` waits for `sequence.tsv` to grow past N rows.
