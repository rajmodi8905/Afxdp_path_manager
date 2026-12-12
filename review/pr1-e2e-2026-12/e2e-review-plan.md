# End-to-end hardware review plan for PR #1

Status: waiting. Harsh's campaign is running on amma. Until he says it's finished, we do nothing on the server: no SSH, no reads, no builds.

## Rules for the whole review

- Read-only until the start gate (step 0) passes. Then all hardware work goes through the same hardware lock his harness uses (`bench/results/.paper-hardware.lock`), so we can never overlap a run.
- Never touch his directories (`~/Afxdp_path_manager`, `/tmp/afxdp-pr1-review`, `bench/results/review-full-*`). Our work goes in a new directory, `~/pr1-e2e/` (the name is up to you), and results in `~/pr1-e2e/results/`.
- **sudo:** I won't type your password. Before step 3, pick one:
  - (a) you run the root steps yourself in a terminal from commands I prepare;
  - (b) you add a narrow `NOPASSWD` rule for the harness entry point;
  - (c) Harsh runs them.
- Every check has a pass rule written down before it runs. No moving the goalposts after seeing a number.
- **Stop rule:** if anything we run looks like it affects the host's state (XDP attached, hugepages, IRQ affinity, governor), restore it with the harness's own restoration check and record it.

## 0. Start gate: is he done?

Confirmed from GitHub first; then one short read-only check.

| Check | Pass |
|---|---|
| PR comment from Harsh saying loss/load, chain sweep, copy profiling and matched baselines are finished | Posted |
| Each stage's `campaign-status.json` | `status: complete` (or `stopped` with a stated reason) |
| Root benchmark processes (`run_point`, `bench_capacitygen`, `onvm_mgr_combined`, `kni_*`, `continue_*`) | None running |
| Hardware lock `.paper-hardware.lock` | Free (non-blocking `flock` succeeds) |
| DUT ports `enp129s0f0np0` / `enp129s0f1np1` | No XDP attached; management route unchanged |

If any check fails, stop and ask Harsh.

## 1. Offline verification (no hardware, ~1–2 h)

Done on my Mac from the pushed branches, plus a read-only copy of the raw data.

1. **Data integrity:** hash every published point against the server's raw tree, for all four stages (loss/load 32/32, chains, copy profiling, baselines). Pass: 100% identical.
2. **Reproduce every report:** rerun each stage's reporter on a clean export and require byte-identical output. Also export the latency CDFs (`--cdfs`), which need the raw samples; run that only after the lock is free.
3. **Search history (F4):** pull the full `attempts` from each `campaign-status.json`. For each NDR/PDR:
   - count the failed 30 s groups before acceptance;
   - check that no failed group lies at or below the accepted rate. A failed group below the accepted rate means pass/fail at that rate is not reproducible.
4. **Code review of the three new stages** (`chains.py`, `chain_plan.py`, `perf_profile.py`, matched-baseline scripts, `runtime_cleanup.py`):
   - a fixed core budget per chain length;
   - the 1–4 NF cap enforced;
   - the copy-profiling build identical except for the copy;
   - the baselines matched on cores, queues, chain length and frame sizes.
5. **Claims audit:** every number in the README, `docs/zero-copy.md` and `docs/review-status.md` must trace to a file in `results/` that a script checks. Any claim that doesn't trace gets listed.
6. **Earlier review findings (F1–F7):** for each, mark fixed / answered / still open, with evidence.

## 2. Host audit before any traffic (~15 min, read-only)

Record the state before and after, so we can prove we left the host as we found it:
- kernel command line and governor;
- turbo and C-states, SMT and IRQ affinity for the DUT queues;
- irqbalance;
- hugepages;
- NIC channels, pause frames, link speed and firmware;
- XDP attachments;
- default route;
- background services (Open WebUI, GNOME, agent sessions).

Ask the user/Harsh to stop the non-essential services for our window, or at least record them.

## 3. Clean build of the exact PR head (~30–45 min)

1. Fresh clone of the PR head into `~/pr1-e2e/src`, following the README exactly, as a new user would. Every step that needs a fix becomes a README finding.
2. `make build`, `make test`, `make analysis`, `make analysis-review`, `make verify-release`.
3. **Binary identity:** compare our `onvm_mgr_combined`, `af_xdp_kern.o`, `simple_forward` and `bridge` with the frozen copies in his `inputs/` directories. If they're not bit-identical (build paths can differ), compare the stripped `.text` and record the difference. We measure with his frozen binaries, and with ours as a check.

## 4. Correctness on hardware (~45 min, needs root)

| Test | Pass rule |
|---|---|
| 8 route gates (off / A2O / O2A / bidir × release / `VALIDATION=1`) | Zero illegal transitions, zero copy counters, 65,536/65,536 frames at shutdown |
| Zero-copy proof on the release binary | `memcpy` uprobe: zero packet-sized calls; RX→TX address identity on a sample |
| NF crash: SIGKILL and SIGTERM of `bridge` under load, 3× each | All frames accounted for; traffic resumes |
| Restoration after every test | Harness `verify_restoration` passes |

## 5. Independent spot replication (~1.5 h, needs root)

We don't rerun the whole campaign; we sample it. Frozen binaries and his harness, but our own invocation and output directory.

- **Points:** 8 variants × {64 B, 1024 B} at his reported PDR rate, 3 × 30 s each, plus one 50%-PDR latency run.
- **Pass rule:** loss ≤ 0.1% in at least 2 of 3 runs, and median rx Mpps within ±5% of his median. For latency: p50 within ±20%, and p99 within his [min, max] band or ±30%.
- **On a mismatch:** rerun once. If it persists, it's a finding (environment drift or a selection effect), not a silent retry.
- **NDR check:** for 3 variants, run 3 × 30 s at his NDR rate. Report how many hit zero loss; this measures how stable NDR is (F3).
- **Chains (once his sweep is done):** replicate the 1-, 2- and 4-NF points for native, ONVM and mixed at 64 B, at his PDR.

## 6. The O2A ceiling (F1), our own investigation (~1–2 h)

The paper depends on this, so we confirm it ourselves:

1. Sweep the O2A loss rate, 0.05 → 2.0 Mpps, about 10 rates, 30 s each, 64 B.
2. At each rate, log drops per stage from the manager counters: RX ring, fill debt, A2O/O2A IPC rings, NF rx/tx queues, TX completion.
3. Classify the curve:
   - dropped packets per second roughly constant → a periodic stall;
   - loss growing with rate → a queue or capacity limit.
4. If a stall: use `perf sched` / `perf record` on the manager and IPC cores at the PDR-failing rate to find what blocks.
5. Repeat at the PDR rate with turbo and C-states off, to see whether the environment causes it.

## 7. Write-up and decision

- One review on the PR containing:
  - the pass/fail table for steps 1–6;
  - the replicated vs reported numbers;
  - the restoration proof;
  - a clear call on whether each paper claim is supported.
- A merge recommendation for the release part of PR #1, separate from the paper readiness verdict.
- Clean up `~/pr1-e2e` only after you say so.

## Time and what is needed from you

- **Hardware time:** about 4–5 h of exclusive server time, best in one booked window that Harsh knows about.
- **Offline time:** about 2 h before that, which doesn't touch the server.
- **From you:**
  - the sudo choice (above);
  - an agreed window with Harsh;
  - the go-ahead to stop background services on amma during the window.
