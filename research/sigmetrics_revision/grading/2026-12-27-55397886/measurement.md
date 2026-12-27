# Review: XPM, Zero-Copy Interoperability for Heterogeneous Network Function Chains

Reviewer role: measurement and modelling. Rubric 1.0. Paper commit 55397886.
I wrote no part of this paper. I read the PDF with its appendices, the rubric, and the files in `data/`, and nothing else in the repository. Confidence: 4 of 5.

## Summary

XPM is a manager that lets OpenNetVM processes and in-process native functions pass the same AF_XDP frames by transferring ownership, with recovery of a failed OpenNetVM NF. The measurement study finds that the mlx5 driver copies frames of up to 256 B when transmissions back up, shows by intervention that this path causes a large capacity loss, and fits a two-state rate model to it. The driver finding is real and useful, but the model is a post hoc interpolation, one of the abstract's rankings is confounded and reversed in the paper's own earlier campaign, and rates for the same configuration move by about 20% between campaigns without explanation.

## Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem and significance | 2.5 | Need for mixed chains is argued in §1–2, not shown. On the motivating scan, encrypt, monitor chain, transfer gives no capacity (Table 6). The remaining benefit is functional: a kept interface and NF recovery (§6.1, §6.6). |
| C2 Novelty | 3.0 | Permanent DPDK mbufs over a two-port shared UMEM plus a recovery protocol across both runtimes (§3). No compared system has this. CNDP already has the shared UMEM, fixed per-frame headers and home-pool return (§8). The driver path is documented in a 2019 commit; its persistence and cost are new (§6.3.1). |
| C3 Design and correctness | 3.5 | Precise states, invariants, boundary guard and grace period (§3.2–3.4, Fig. 3). 20 fail-stop trials and 5,000 fixture attempts (§6.6). Trials run at 0.5 and 1.0 Mpps and 64 B only, the fixture uses a model of the manager's recovery, and a native NF crash stops both chains. |
| C4 Evaluation soundness | 2.5 | The driver intervention and the 1518 B copying result are solid. The single-kind ranking is unmatched and unstable (Table 9, §6.4). The 4.14 Mpps claim rests on two 5 s trials per size in one session. The 3.69 Mpps of §6.2 is 22–41% above the rates of the same chain and program in Tables 2 and 4. |
| C5 Modelling and insight | 3.5 | Causal explanation confirmed by intervention (Table 7), partly replicated on xdpsock. The two-state model is post hoc and loses to a one-parameter rule. The IRQ model loses to a constant on both registered sets (Table 13). Low-load demands miss by 1.6–7.5× (§6.3.3). |
| C6 Presentation | 3.0 | An expert can follow it. Sixteen tables, two XDP programs, two kernels, three interrupt layouts and several search rules make the thread hard to hold. Some numbers conflict without explanation. |
| C7 Reproducibility and integrity | 3.5 | Derived data reproduce every number I tried. Failed predictions, unfavourable sessions and search rules are reported (Table 3, Table 13, App. H). The artifact is planned, and the 14–15 December campaign is not in the inputs. |

## Caps

**K3 (total at most 2.5) applies.** Two abstract sentences omit a condition that changes what the reader concludes.

1. *Single-kind chains.* The abstract says that frameworks built for one kind of NF are faster "in our tests". Two conditions are missing.
   - XPM runs its slower classifier, and both baselines run a redirect program (Table 9 caption).
   - In the 14–15 December campaign XPM was 3–6% *faster* than ONVM over AF_XDP at both sizes (§6.4).
   - The confound is as large as the effect. The classifier lowers XPM's saturated rate to 0.74 of the redirect rate (3.06 against 4.14 Mpps). From the saturated trials in `review3-reference-trials.csv`, XPM delivers 0.72–0.74 of ONVM over the PMD in all four cells of Table 9. If I remove the classifier's 86 ns per packet, XPM's four rates become 4.6–4.8 Mpps against 4.6–4.7 for the baseline. This is an estimate across different layouts, not a measurement, but the ranking is not established.
2. *The model.* The abstract says the model "predicts" twelve other rates within 4.0%. §6.3.1 says the model was written after the trials, "explains them", and "has not been tested on new ones". In nine of the twelve cells a constant is as good or better.

The first omission works against the authors, and the body discloses both. I see no integrity problem. Both can be fixed by wording, and the first also by one experiment.

K1, K2 and K5 do not apply. K4 does not apply: the obvious stronger design, a mixed chain over the mlx5 PMD, is missing, but §6.4 says so.

## Abstract, sentence by sentence

| Sentence | Verdict | Evidence |
|---|---|---|
| Background, design and "stock kernel" sentences | Accurate | §2–3 |
| Saturates at 4.14 Mpps, within 4% of a one-port forwarder | Accurate, under-qualified | Recomputed medians 4.11–4.15 Mpps; 2.3–3.6% below xdpsock. One session, two 5 s trials per size, 7–12% loss. xdpsock was measured at 64, 128, 1024 and 1518 B only, in another session. |
| Between 128 and 256 bytes a backlog makes the driver copy | Accurate | `egress-inline-trials.csv`: copy share at or above 0.98 in overloaded trials |
| Copying persists and removes up to 62% | Accurate | 1 − 1.560/4.141 = 62.3%. The flag-off control at 256 B gives 61%. Persistence is inferred from whole-trial averages. |
| Model predicts twelve others within 4.0% | **Misleading** | See cap K3 and weakness 1 |
| Transfer carries 38–39% more 1518 B packets | Accurate | 2.902/2.089 = 1.389. The second session uses 2.040 Mpps for copying, where one of five trials failed. The classifier program is not named. |
| No capacity gain when encryption limits | Accurate | Table 6 |
| Similar loss-limited rates, 1.9× cycles per packet | Accurate, under-qualified | 21,378/11,363 = 1.88 at 1.31 Mpps, a third of capacity. At each system's confirmed rate the ratio is 1.66–1.74, and 1.41 at 128 B. "Similar" covers −51% to +37% (Table 3). |
| Frameworks for one kind of NF are faster in our tests | **Misleading** | Unmatched XDP programs, and reversed for ONVM in the 14–15 December campaign |
| 20 trials that kill an NF, 92.6 ms median | Accurate | Median 92.6, range 50.8–103.5, no unaccounted frames. Ten of the 20 use SIGTERM. Loads are 0.5 and 1.0 Mpps. |

No abstract sentence is numerically false.

## What I recomputed

| Quantity | Paper | Mine |
|---|---|---|
| Redirect saturated rate, 64/384/768/1024/1518 B | 4.11–4.15 | 4.131, 4.146, 4.111, 4.141, 4.131 |
| Capacity removed at 256 B | 62% | 62.3% |
| Copy model c0, c1 | 23, 154 ns | 23, 154 ns |
| Largest held-out model error | 4.0% | 3.98% (redirect, 192 B) |
| Mean error, six small held-out cells, model and constant | 1.7%, 40% | 1.71%, 39.7% |
| Transfer over copy, 1518 B | 39%, 38% | 38.9%, 37.8% |
| Cycles per packet, XPM over fused | 1.9× | 1.88 at 1518 B, 1.86 at 64 B |
| Cycles per second, XPM and fused | 28.0–28.3, 14.9–15.2 G | 28.05–28.28, 14.91–15.20 G |
| Recovery gap | 92.6 ms | 92.6 ms |
| IRQ model and constant, first set | 10.8%, 9.0% | 10.8%, 9.0% |
| IRQ model and constant, second set | 29.2%, 28.1% | 29.2%, 28.1% |
| Repeating the archived rate, first set | 7.8% | 7.8% |

## Strengths

1. The driver experiment is good measurement work. A one-byte change (256 to 257 B) and a flag change both isolate the cause, with driver counters to confirm the state (Table 7).
2. The lessons in §7 travel: a zero-copy socket may sit on a copying driver, and a loss-limited rate can measure a slow state.
3. The paper reports results against itself: a losing IRQ model, the 19 December session, the fused adapter's lower CPU cost, and faster kernel bypass.
4. The 38–39% copying result holds in two sessions with the same binaries and placement.
5. The protocol is specified well enough to argue about, and every recovery trial has a balanced frame audit.

## Weaknesses, in order of importance

**1. The two-state model is much weaker than the abstract implies (§4 Eq. 3, §6.3.1, Fig. 5).**
- It was written after all 77 trials were seen.
- Of twelve held-out cells, eight have the model equal to the constant, and in a ninth (classifier, 128 B) the constant is better (1.8% against 3.3%). Three cells test the copying term. One of them, classifier at 256 B, repeats a calibrated rate under the other program. The other two, at 192 B, interpolate between the calibration points 128 and 256 B.
- The only baseline is a constant with no size term. A simpler rule, a fixed copying time per byte set from the 256 B rate alone, does as well or better on the three informative cells: 2.8%, 0.7% and 0.1%, against 4.0%, 1.9% and 0.1%. It also gives the 128 B redirect rate within 4% without using it for calibration.
- The parameters are not identified. Other choices of the two copying cells give c0 from −54 to +62 ns and worst errors from 3.3% to 13.2%. The reading of c1 as one memory access per line is not tested.
- The model does not predict when copying starts, so it does not predict the loss-limited rate, which is what most of the paper reports.

**2. The paper's own earlier data disagree with the model and with its constants (§6.3.2, Fig. 6, `ingress-figure.csv`).**
- The 56 earlier runs contain four 128 B trials with more than 5% loss. They deliver 3.74, 3.26, 3.02 and 2.92 Mpps. Equation 3 allows at most 3.01. At 4.69 Mpps offered, the 128 B point sits on top of the 64 and 1024 B points in Fig. 6, with no copying penalty.
- The earlier runs saturate at 3.80–3.82 Mpps at 64 and 1024 B. This matches neither program in Fig. 5 (3.06 or 4.14).
- The paper limits the comparison to 25–26 December and does not mention these trials.

**3. The single-kind comparison does not support a ranking (§6.4, Table 9).** See cap K3. XPM's one-NF rate fell from 4.21 to 3.23 Mpps between campaigns, the cause is unknown, and the order of the two systems flipped with it. This needs a redirect-only XPM run and an explanation of the drop before any ranking goes in the abstract.

**4. The same configuration gives different rates, and the paper does not always say so.** For the O2A chain with the classifier and the shared interrupt:

| Frame | Confirmed rates (Mpps) |
|---|---|
| 64 B | 2.930, 2.805, 2.320 (all 19 Dec); 3.011, 2.940 (25 Dec) |
| 128 B | 2.417, 2.953, 2.943 (all 19 Dec); 3.000, 2.939 (25 Dec) |
| 1518 B | 3.69 (16 Dec); 2.867, 2.902 (19 Dec); 2.624, 2.811 (25 Dec) |

- The 2.930 and 2.417 Mpps entries are in `benchmark-update-values.csv`. The paper calls the 2.320 Mpps rate low but does not mention the 2.417 one.
- The 3.69 Mpps in "Both directions" (§6.2) is a loss-limited rate, and it is 22% above the later *saturated* rate of 3.01. The text does not comment on it. Table 1 shows only a kernel change.
- In Table 8, the control at 128 B and 3.50 Mpps loses 0.7%, 2.4% or 13.4%, depending on the row. The caption warns the reader but does not explain it.
- These gaps are as large as several claimed effects, such as the 5% and 18% at 512 B. Confidence intervals in the inputs are marked "within session only".

**5. "Sharing buffers costs little throughput" does not follow from the experiment (§1, §6.3).** XPM, both adapters and xdpsock all saturate within about 10% of each other. The paper shows that loss occurs in the kernel receive path, before user space. A stage behind the bottleneck does not change capacity, so matching xdpsock shows that the kernel stage dominates. It does not measure the cost of sharing. The split-interrupt result supports this: one more interrupt core lifts the *classifier* chain to 4.26 Mpps at 64 B, above the redirect chain's shared-layout limit. The comparison also puts several polling cores against one.

**6. The headline saturated rates have thin support.** Each redirect rate outside 128–256 B is a median of two 5 s trials in one session. The paper presents saturated rate as the more robust metric, so it should be repeated across sessions.

**7. Persistence is inferred, not shown.** The metastable-failure claim uses copy shares averaged over whole trials. A direct test would apply a short burst at a sustainable load and show copying continuing afterwards. A time series of the copy counter would do. The xdpsock trials with 6%, 47% and 83% copying need this, because an average cannot separate a late start from an exit.

**8. The registration is described too strongly (§6.3.1).** `egress-inline-predictions.json` states that 25 December runs had already shown 99% copying at 192 and 256 B, and almost none at 384 B and above. Three of the six registered outcomes were therefore known. The new ones are the two flag-off outcomes and 257 B. Those are the important ones, so the paper should say this.

**9. The main benefit has no measured baseline (§6.1, §6.6).** Recovery is the argument for XPM over the fused adapter. The paper reads the adapter's behaviour from source and does not kill an adapter NF.

**10. Smaller points.**
- At 192 B, two of three xdpsock trials drop packets with some copying (16.6% loss with 47% copied, 2.3% with 6%). The text says one of three.
- In the 20 December replay at 128 B and 3.50 Mpps, the fused adapter loses 4–9% and redirect XPM 14–17%. This reverses the 128 B order of Table 2. Appendix A says only that neither meets the limit.
- The adapters use the same driver with the copy path enabled, and they drop to about 2.36 Mpps at 128 B. Nothing explains this, and no adapter run disables the flag. XPM's 30–37% lead at 128 B may come from this path.
- In the copying state at 192 B, p99 latency is about 15 ms against 0.12 ms below it (`compact-review-points.csv`). This is a stronger result than some that are in the paper, and it is not reported.
- The H3 test (§6.3.3) has one informative held-out point. Past the knee the imposed delay is over 88% of the demand.

## Desk checks

| Check | Result |
|---|---|
| D1 | Pass. Content ends on page 20. The call allows appendices without a length limit, for support of the claims. |
| D2 | Pass from the PDF |
| D3 | Pass, §5 |
| D4 | Pass on the sample I checked: refs 1, 5 and 7 exist and match their use |
| D5 | **Incomplete.** §5 says what the artifact will contain but not where it will be hosted |
| D6, D7 | Cannot be checked from the PDF |

## Questions for the authors

1. What does redirect-only XPM deliver on the chains of Table 9?
2. Which XDP program and kernel produced Fig. 6, and why does its 128 B point at 4.69 Mpps show no copying penalty?
3. Why did the classifier chain's 1518 B rate fall from 3.69 Mpps on 16 December to below 2.91 afterwards?
4. Do the adapters recover at 128 B when the driver flag is off?
5. Does copying outlast a short burst when the offered load is below fast-state capacity and above slow-state capacity?

## Fixes most likely to raise the score

1. Test Equation 3 on new sizes (for example 96, 160 and 224 B), on both programs and on xdpsock, with predictions registered first. Compare it with the one-parameter rule. In the abstract, say that the current model was fitted after the fact, or drop "predicts".
2. Run redirect-only XPM on the single-kind chains. Until then, add both missing conditions to the abstract sentence or remove it.
3. Boot the older kernel again and find the cause of the 20% drop. Add one table that lists every rate per configuration.
4. Repeat the saturated-rate sweep in at least three sessions, with longer trials and between-session ranges.
5. Kill an adapter NF and report the outcome beside XPM's.
6. Replace "sharing buffers costs little" with the supported claim: the kernel receive stage limits all of these designs.

## Verdict

The weighted total is 2.95, which the script rounds, and K3 limits it to 2.5: weak reject. The driver study could anchor a good SIGMETRICS paper once its model has faced new data and the cross-campaign drift is understood.
