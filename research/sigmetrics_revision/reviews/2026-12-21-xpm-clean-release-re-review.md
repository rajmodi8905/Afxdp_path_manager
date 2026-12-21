# Re-review: PR #3 (`xpm-clean-release`) after Harsh's 21 Dec revision

**What was reviewed:** the four commits Harsh pushed after the first review (`c4a92111`):

| Commit | Time (IST) | What it does |
|---|---|---|
| `212e2a94` | 20 Dec 23:03 | Reports the fixed-rate redirect replay in the manuscript |
| `3cf2d9c9` | 21 Dec 21:21 | Fixes the datapath and PDR-survey issues from the review |
| `74583388` | 21 Dec 21:21 | Revises the manuscript and the evidence guide |
| `9ddfae82` | 21 Dec 21:22 | Uses repeated PDR surveys in the follow-up campaign scripts |

That's 41 files, +565/−533 lines. The paper is now 20 pages, with references starting on page 19.

**How it was checked:**
- I read the code diff line by line and compared the paper's old and new text word by word.
- I recomputed the redirect replay from `reproduce/inputs/redirect-replay-points.csv`.
- I ran the PDR-search unit tests (12 pass) and `reproduce/smoke.sh` (passes). CI on `9ddfae82` is green.

---

## 1. Verdict

**Still reject in current form, overall 2 out of 5.** Presentation and honesty improved clearly. Soundness didn't, and one new problem makes the main comparison weaker than before.

| Criterion | 20 Dec | 21 Dec | Why it moved |
|---|---|---|---|
| Overall | 2 | **2** | Better written and more honest. The central comparison is still unsupported, and is now partly hidden |
| Novelty | 2.5 | 2.5 | CNDP and MiddleNet are now cited, but the paper doesn't contrast XPM with CNDP's closest mechanisms |
| Soundness | 2 | **2** | No new measurements; the replay in the paper contradicts its own headline (N2) |
| Modelling | 1.5 | 1.5 | Now a figure, and it openly says it can't predict IRQ or XDP-program changes |
| Presentation | 2.5 | **3** | KNI is demoted, the latency mismatch and the 1.48× claim are gone, FLASH is matched, freezes and overload are disclosed |
| Artifact | 3 | 3 | Code fixes, CI green. Raw data, licenses, tags and anonymity are mostly unchanged |

**What Harsh got right:**
- He fixed the real code bugs correctly.
- He removed the strawman and mismatched comparisons.
- He disclosed what the data can't support: no between-session variance estimate, overload in the TCP test, the host freezes, and the model's limits.

**What still blocks acceptance:** the paper no longer has a comparison that survives its own data. The abstract's single head-to-head claim (1518 B) isn't reproduced by the replay in the same section.

---

## 2. Status of each earlier weakness

| # | Weakness (20 Dec) | Status | Evidence |
|---|---|---|---|
| W1 | No clear thesis | **Open** | The intro still promises "a measurement study of the architectural alternatives". The abstract now leads with one favourable size (1518 B) and concedes CPU cost to the adapter. There's still no experiment showing something only XPM can do |
| W2 | Session-to-session instability, best-session quoting | **Partly** | Disclosed: §Method now says "The evaluation does not estimate between-session variance" and calls confirmed points "a finite-duration lower bound". Survey now uses a majority of 3 short trials. **Not fixed:** no data has been taken with the new search; the confirmation back-off (−5% per failure, −25% after 11) is unchanged; §Deployment still quotes 45.42 Gb/s from the best of three O2A sessions |
| W3 | Shared ~4.2 Mpps single-queue ceiling, no hardware reference | **Open** | No ceiling measurement was added. The ONVM-only 1.04–1.06× lead over stock ONVM is still smaller than the session spread |
| W4 | Dated or straw-man baselines | **Mostly fixed** | KNI is now a "historical deployment reference" with no ratio and no latency comparison. FLASH is matched one NF to one NF at 2.0 cores each (3.96 vs 4.05 Mpps), its mode is stated, and the paper says the two were measured in separate campaigns. **Still open:** the ONVM baselines use DPDK 20.05 without `shared_umem` or `busy_budget` |
| W5 | Zero-copy gains little end to end | **Partly** | The 1.48× copy headline is gone. The abstract now claims only the 1518 B cache-miss reduction, which the data supports. The 128 B and 256 B dips are still unexplained ("do not identify the cause") |
| W6 | Model too thin | **Open, disclosed** | The model is now a figure, and the text says "the calibration absorbs receive-queue service into C, so it cannot predict the effect of changing IRQ placement or the XDP program". Those are the two effects the paper measures |
| W7 | Novelty and related work | **Partly** | Added CNDP (one sentence: "also uses AF_XDP as its packet I/O layer"), MiddleNet, DPDK 19.11. The paper now cites 25 works. It still doesn't say how XPM differs from CNDP's per-frame pktmbuf, per-port regions and home-pool return, which are the closest overlap. OVS AF_XDP is cited; VPP af_xdp, SPRIGHT, L25GC, Parola, Cai and FTMB/CHC are still missing |
| W8 | Functional limits and the NEXT bug | **Code fixed, untested on hardware** | The NEXT fix is correct on all three paths (ingress `chain_index = 1`, A2O `= target_stage`, egress increments before indexing) and matches stock ONVM and the NF library. Only one unit assertion was added (A2O `chain_index == 2`), and no test runs an NF that returns NEXT. Limitations now say "each packet can cross between the two interfaces once" |
| W9 | Negative deployment results framed as positive | **Fixed in text** | TCP: "the co-load conditions characterize overload … goodput remains a small fraction of the idle rate". Recovery: the paper says the 1 ms polling change came after the measurements. C1 hasn't been re-run, so the 2.07 s outage stands |
| W10 | Disclosure and provenance | **Partly** | The freezes are disclosed (kernel 6.8.0-149, "no cause was established"), and so is the late addition of the redirect-only program. There's still no table mapping each result to its build, kernel and date. **New gap:** the release code now differs from the code that produced every published number (N5) |
| W11 | Presentation | **Improved** | The model is a figure, units are fixed, the implementation section is expanded, the hypothetical motivation is now concrete. Still dense; still few result figures |
| W12 | Artifact and anonymity | **Mostly open** | The email is removed from `docs/dpdk-sdk.patch`, but `From: HarshDhru23` remains there and in `.gitmodules`. The manuscript is still in a public repo under a personal account. 22 new C/H files still have no license header; only `af_xdp_kern.c` gained an SPDX line. The raw-data bundle is still unpublished, and the pinned commits are still untagged |

**Code fixes I checked and agree with:**

| Fix | Assessment |
|---|---|
| NEXT `chain_index` | Correct (W8) |
| Poll mode (`-p`) refill after timeout (`onvm_afxdp.c:2697`, `onvm_combined_dpdk.c:351`) | Correct: timeouts now fall through to receive and refill |
| Copy-mode idle TX kick (`afxdp_complete_tx_idle`) | Correct: kicks only in copy mode, so zero-copy behaviour is unchanged |
| XDP parser: `ihl ≥ 5`, fragments passed to Linux, real `bpf_htons` | Correct. It adds a branch to the classifier path, so classifier results may shift slightly (N5) |
| `global_exit` as `_Atomic` with a lock-free static assert | Correct |
| Invalid NF action no longer abandons the rest of the batch (`onvm_pkt_common.c`) | Correct |
| ~260 lines of commented-out TX thread and "TEST CHANGE"/"NEW:" comments removed | Done |

**Still not fixed:**
- the validation-build frame leak (`onvm_afxdp_frames.c:196`);
- the leak when an NF dies while starting (`control.c:971`);
- instance IDs never reused, so restarts stop after ~127 crashes;
- the silent drop of OUT packets past `max_count`;
- `atoi` on command-line arguments;
- the dependence on DPDK 20.x ring internals;
- `o2a_frame_reserve_blocked` is still never incremented, yet a test asserts it is 0.

---

## 3. New problems introduced by the revision

### N1. The adapter comparison now shows only the one size where XPM wins
- **Then:** Table 4 showed four sizes. At 64 B, 128 B and 1024 B the fused adapter beat redirect-only XPM: 3.611 vs 1.760, 2.308 vs 2.194, 3.587 vs 3.437 Mpps.
- **Now:** the table shows only 1518 B, the one size where XPM leads, and the abstract opens its results with that size.
- **What's still in the paper:** the other sizes are still in `reproduce/inputs/benchmark-update-values.csv`, but not in the text. The paper's only hint is the intro's sentence that "relative rates depend on frame size".
- **How a reviewer will read it:** a reviewer who opens the artifact will call this selective reporting.

### N2. The paper's own replay contradicts its 1518 B headline
The new replay re-runs the 18 Dec redirect-only operating points, alternating both systems at the same offered load. Recomputed from `redirect-replay-points.csv`, the "other IRQs moved off the benchmark CPUs" condition gives:

| Frame | Offered (Mpps) | XPM redirect: runs passing 0.1% loss | Fused adapter: runs passing |
|---|---|---|---|
| 64 B | 3.618 | 4 of 5 | 3 of 5 |
| 128 B | 3.196–3.500 | 4 of 8 | **0 of 8** |
| 1024 B | 3.579 | **2 of 5** | 5 of 5 |
| 1518 B | 3.675 | **3 of 5** | 5 of 5 |

**What the table shows:**
- **At 1518 B, the replay reverses the headline.** XPM failed 2 of 5 runs at 3.675 Mpps, which is 7% *below* its claimed PDR of 3.958. The adapter passed every run at its own claimed PDR (3.675 vs 3.682).
- **At 1024 B,** the adapter is clearly more repeatable.
- **At 128 B,** XPM is.

**How the paper reports it:** only XPM's median delivered rates (3.617, 3.196, 3.574, 3.673 Mpps) and "some replay trials exceed the loss limit at each frame size". It leaves out the adapter's pass counts entirely. It also puts delivered rates of runs that *failed* the loss criterion in the same paragraph as PDRs.

**What it amounts to:** the evidence available today doesn't support "redirect-only XPM reaches a higher confirmed rate than either adapter layout at 1518 B". Both the abstract and §Adapter currently say it does.

### N3. The search fix hasn't been exercised, and the rest of the search is unchanged
- **Not yet used:** `survey_majority` is unit-tested but has produced no data. Every number in the paper still comes from the old one-trial survey.
- **Confirmation unchanged:** it still backs off 5% after each failed group, so one unlucky run can still pull the result down.
- **New edge case:** when one survey trial is censored and the other two disagree, `survey_majority` raises `SourceCensored`. `search()` then treats that as a failing upper bound, so a single random event can still cap the search.

### N4. The comparative claims now rest on data the paper admits it can't test
§Method now says between-session variance isn't estimated. That's honest. Together with N2, though, it means the paper has no inferential basis for any "faster" or "slower" statement against the adapter or stock ONVM. A SIGMETRICS reviewer will stop at this sentence.

### N5. The released code differs from the measured code, and the paper doesn't say so
These changes touch the datapath, and no number was re-measured after them:
- the ingress `chain_index` change runs on every ONVM packet;
- the XDP classifier gained a fragment check;
- the copy-mode idle kick changes TX behaviour;
- the NF library's startup polling changed.

Most are probably performance-neutral for the zero-copy, busy-poll configuration. But the artifact's PR description claims the release backs the paper, so the paper needs either a re-measurement or a note listing the differences. The PR itself says hardware validation is still open.

### N6. A scope decision for you: the KNI headline is gone
Your paper-scope rule had three headline comparisons: native vs FLASH, ONVM vs stock ONVM, and full architecture vs KNI, which "must win". With KNI demoted (which I agree with), the comparison XPM had to win is now against the zero-copy adapter, and that one isn't a win. The paper needs a new answer to "why use XPM" (step 1 below).

---

## 4. Suggested next steps

**Dates:** today is 21 Dec. Abstract due **4 Jan** (14 days), paper due **11 Jan AoE, which is 12 Jan, 17:29 IST**. All times IST.

**Hardware needs:** amma, the VPN and a fresh root grant (the last one has expired). Never use the split-IRQ or second-queue layouts that froze the host.

### Step 1: fix the reporting and choose the claim (22 Dec, no hardware)
1. **Restore all four adapter sizes** in Table 4, from the same interleaved session. Add the replay pass counts for *both* systems (the table in N2).
2. **Remove the 1518 B "higher confirmed rate" sentence** from the abstract and §Adapter until step 3 confirms it across sessions.
3. **Choose the thesis.** Recommended: "XPM provides bidirectional zero-copy crossings between native AF_XDP and unmodified-source ONVM NFs on a stock kernel without SR-IOV, at throughput equivalent to the best zero-copy adapter within ±X%". Back it with an equivalence test in step 3, not a "faster" claim. Then rewrite contribution 3 and the abstract around it.
4. **Add a short "measured build vs released build" note** (N5) until step 2 re-measures.

### Step 2: check the revised code on hardware (23 Dec, about 4 hours on amma)
1. **Regression check:** at the archived operating points, 5 runs each, alternating with the old build:
   - ONVM-only, one NF, 64 B;
   - mixed O2A at 64 and 1518 B (redirect and classifier).
2. **Show the NEXT fix works:** run an ONVM chain whose NFs return `ONVM_NF_ACTION_NEXT`, either an upstream example that does or a 10-line test NF. Verify each packet is delivered once, in order, and the frame audit is clean.
3. **Re-run C1 recovery** with the 1 ms library polling: 20 trials, about 1 hour. The outage should fall from 2.07 s to tens of milliseconds, which turns a weakness into a result.

### Step 3: the campaign the paper actually needs (24–31 Dec, about 4–5 days on amma)
1. **Fix the confirmation step and the edge case before running.**
   - *Confirmation:* estimate pass probability per rate from repeated runs (an MLRsearch-style method), or at least restart each confirmation from the survey rate instead of descending.
   - *Edge case:* treat "censored plus disagreement" as an unknown that gets re-measured, not as a failing upper bound.
2. **At least three independent sessions on different days,** one build and one kernel, in randomised interleaved order:
   - XPM redirect vs fused and dedicated adapter, at 64, 128, 1024 and 1518 B (top priority);
   - XPM-ONVM vs stock ONVM, one NF, 64 B and 1024 B;
   - copy vs transfer at 64, 128, 256, 512 and 1518 B, if time allows;
   - plus hardware ceilings on the same cores, once per session: `testpmd` io-fwd on the bifurcated mlx5 driver, and `xdpsock` l2fwd.
3. **Report** the median across sessions with bootstrap confidence intervals and loss-versus-offered-load curves. Use TOST equivalence tests for any "on par" statement.

### Step 4: give the model a real IRQ stage (26 Dec–2 Jan, mostly offline)
1. **Add an explicit NAPI/IRQ stage,** fitted from the existing perf profiles, so the model predicts shared vs split IRQ (2.32 vs 4.26 Mpps at 64 B) and classifier vs redirect-only (about 117 ns per packet).
2. **Register at least five held-out predictions in advance** and measure them in one of the step 3 sessions.
3. **Plot prediction against measurement.**

### Step 5: writing and related work (27 Dec–10 Jan, alongside the runs)
1. **Add a paragraph contrasting XPM with CNDP's** per-port UMEM regions, per-frame pktmbuf and home return, and say exactly what XPM adds: crossings between two execution environments, unmodified-source ONVM NFs, and a frame audit that spans both.
2. **Add the missing citations:** VPP af_xdp, SPRIGHT, L25GC, Parola (CCR 2023), Cai (SIGCOMM 2021), FTMB/CHC.
3. **Add a provenance table** (appendix or artifact) mapping each result to its campaign, date, kernel and build hash.
4. **If the modern DPDK AF_XDP PMD** (`shared_umem`, `busy_budget`) can't be run in time, say so in Limitations.

### Step 6: artifact and anonymity (before 4 Jan)
1. **Make the repository private** until the decision, or keep the manuscript off any public branch. Give reviewers an anonymised mirror. Remove `HarshDhru23` from `.gitmodules` and from the patch header.
2. **Publish the raw-data bundle** with an anonymised link, and add BSD-3 / SPDX headers to the 22 unlicensed C/H files.
3. **Tag the pinned commits:** `6dbdf3b5`, `b2712489`, `09527f66`, `7d48f1c4`.
4. **Fix the remaining code items:**
   - the validation-build leak;
   - the leak when an NF dies while starting;
   - instance-ID reuse;
   - command-line validation;
   - the `o2a_frame_reserve_blocked` counter.

### Timeline

| Dates (IST) | Work | Hardware |
|---|---|---|
| 22 Dec | Step 1 (reporting fixes, thesis), fix the search confirmation | — |
| 23 Dec | Step 2 (regression, NEXT, C1) | ~4 h |
| 24–31 Dec | Step 3 campaign (3 sessions), step 4 fitting | ~4–5 days |
| 1–3 Jan | Analysis, figures, model validation; freeze abstract on 3 Jan | — |
| 4 Jan | **Submit abstract** | — |
| 4–11 Jan | Steps 5–6, internal review | — |
| 12 Jan, 17:29 | **Submit paper** | — |

**Fallback:** if step 3 shows XPM consistently behind the fused adapter, centre the paper on the measurement and the model ("where AF_XDP NF chains lose capacity, and a model that predicts it"). Present XPM as the instrument, and make equivalence or a clear capability, not speed, the claim.
