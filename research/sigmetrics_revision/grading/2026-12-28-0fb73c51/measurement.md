# Review: XPM, Zero-Copy Interoperability for Heterogeneous Network Function Chains

Reviewer role: measurement and modelling. Rubric 1.0. Paper commit 0fb73c51. I wrote no part of the paper.
Confidence: 4 (measurement methodology and operational analysis are my area; AF_XDP driver internals less so).

I read the 28-page PDF, looked at the rendered figures, and recomputed results from `data/` with read-only scripts. "Saturated" below means the paper's own definition: median delivered rate of trials that lose more than 5%.

## 1. Summary

XPM is a user-space manager that lets rebuilt OpenNetVM (ONVM) processes and in-process AF_XDP functions pass the same packet buffers to each other, tracks who owns each buffer, and reclaims buffers when an ONVM function is killed. The evaluation finds that XPM is not faster than simpler designs in general: capacity is set by kernel work on one interrupt core, by an mlx5 driver path that copies frames of up to 256 B under backlog, or by a slow function in the chain. The best part is a pre-stated driver intervention that explains a large loss of capacity; the weakest parts are a modelling section that does not predict capacity, and rate comparisons whose session-to-session movement is larger than most of the differences they report.

## 2. Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem and significance | 2.5 | §1 argues the need without evidence that operators have it. On the paper's own motivating chain, transfer gives no capacity gain (Table 6). §6.1 calls the fused adapter "the better choice when CPU time matters most". The remaining benefit is keeping an interface and supervised recovery. |
| C2 Novelty | 3.0 | One permanent mbuf per UMEM frame plus owner tags across two runtimes is a combination no compared system offers. Fixed headers and home-pool return exist in CNDP (§8), the copy path and its workaround were known ([15], [22]), and §6.1 says the recovery protocol "could be added to an adapter". New: showing that the copying state lasts under overload and sets the loss-limited rate. |
| C3 Design and correctness | 3.5 | States, transfers and two invariants are precise (§3.2, Fig. 3), with a grace period and owner sweep (§3.4). I confirm 20 of 20 hardware kills with zero unaccounted frames. Limits: loads of 0.5 to 1.0 Mpps, 64 B only, no recovery trial in the A2O direction, conservation audited only at shutdown, and a native NF crash stops everything. |
| C4 Evaluation soundness | 2.5 | Very open about its limits, but the one-kind comparisons run different XDP programs (Table 9), the ONVM order reverses between campaigns, XPM's own rate fell 23% for unknown reasons (§6.4), and PDR moves up to 55% between sessions (Table 3). |
| C5 Modelling and insight | 3.0 | Causal explanation of a main effect, confirmed by a pre-stated intervention (Table 7). Equation 1 misses by factors of 1.6 to 7.5, the registered IRQ model loses to a constant on both sets (Table 13), and Equation 3 was fitted after the data. |
| C6 Presentation | 3.0 | Honest and precise, but dense. The abstract holds about 15 numbers, and the same chain has many rates in different tables. An expert can follow; a non-expert will lose the thread in §6.1, §6.3.1 and §6.4. |
| C7 Reproducibility and integrity | 3.5 | Failed predictions, failed confirmation groups and unfavourable replays are reported, and §6.3.1 and Tables 2, 3, 7, 9, 11, 12, 13 regenerate from the supplied files. The artifact is "planned". For Tables 5, 6, 8, 14, 15, the 19 December half of Table 4, Fig. 6, Fig. 9 and the 14–15 December campaign I had only summary values or nothing. Two unfavourable items in the data are not in the text (W5). |

Weighted total: 2.9 (weak reject).

## 3. Caps

None applied.

- **K2, false headline claim:** I found no false headline.
- **K3, materially misleading:** considered for three abstract claims (section 5). Each has a wording problem, but the main conditions are stated and the direction of each claim survives my recomputation.
- **K4, missing baseline not disclosed:** a mixed chain over the mlx5 PMD and a redirect-only XPM run in Table 9 are both missing, and the paper says so for both.
- **K5:** no criterion is at 2.0 or lower.

## 4. What I recomputed

| Claim | Paper | Recomputed | Verdict |
|---|---|---|---|
| Redirect saturation at 64, 384, 768, 1024, 1518 B | 4.11–4.15 Mpps | 4.131, 4.146, 4.111, 4.141, 4.131 | Correct. Two 5 s trials per size |
| Loss of capacity at 256 B | up to 62% | 1.560 against 4.141 (1024 B): 62.3%. Against 256 B with copying off (3.982): 60.8% | Correct |
| Equation 3 on 13 other cells | within 3.7% | maximum 3.66%, mean 1.16%. Constant per program: mean 21.6% | Correct |
| Rate times p99 RTT at 192 B | 0.2–1.0% above 32,768 | 32,819 to 33,098 | Correct |
| Transfer over copy, 1518 B, 25 December | "at least 38%" | 2.811/2.040 = 1.378, and 2.040 is a rate that copying failed | See section 5 |
| Fused adapter cycles at common load | half | 11,363 against 21,378 = 0.53 | Correct |
| Gap to ONVM over AF_XDP | 16–29% (PDR) | Saturated: 26.7, 27.7, 26.4, 28.0% | The 16% end is a search artifact |
| Stock ONVM with one NF | 1.7–2.1× | 2.13, 1.89, and 1.70 against 3.234 | Correct |
| Recovery gap | 92.6 ms, 50.8–103.5 | 92.6, 50.8–103.5, n = 20 | Correct |
| IRQ model against constant, mean absolute error | 10.8 vs 9.0%, 29.2 vs 28.1% | 10.75 vs 9.04, 29.19 vs 28.07 | Correct |
| Out-of-buffer ratio, 13 lossy runs | 1.01–1.17 | 1.010–1.167 | Correct |
| Replay of 20 December, passes of five | XPM 4, 4, 2, 3; adapter 3, 0, 5, 5 | the same | Correct |

The arithmetic is reliable. My concerns are about design and interpretation.

## 5. The abstract, sentence by sentence

| Sentence | Verdict |
|---|---|
| Operators "may want to combine two kinds" | Argued, with no evidence of demand |
| What ONVM and AF_XDP are; a chain must copy or track ownership | Accurate |
| XPM shares buffers between compatible, rebuilt ONVM NFs and native NFs written to its in-process interface | Accurate and carefully limited |
| Binds buffers, transfers ownership, reclaims from a failed ONVM NF | Accurate |
| One host, one queue per port, one core for both ports' interrupts | Accurate, and an important limit. It does not say that a second interrupt core raises the 64-byte classifier rate by 41–52% (§6.3.2) |
| "Most loss occurs at the NIC receive queue" | Accurate as a location. The per-run evidence is from the classifier on the older kernel, while the rates in the next sentence are redirect on the newer one. In the later set the ratio falls to 0.17 in one run |
| Saturates at 4.11–4.15 Mpps at 64 B and from 384 to 1518 B | **Misleading by omission.** The numbers are right, but 128 B, one of the four main frame sizes, is left out. It saturates at 3.01 Mpps, 27% lower. 512 B was not run with this program |
| 192 and 256 B "meet a second limit" | Incomplete. 128 B meets it too (Fig. 5; the conclusion says "128 to 256 B") |
| The driver copies; XPM loses up to 62% | Accurate |
| Disabling the copying avoids the loss | Accurate. The flag also disables multi-packet descriptors (§6.3.1) |
| Sharing pays off only in some chains | Accurate |
| Transfer carries "at least 38% more" in both sessions, no more under encryption | **Misleading in the words "at least".** 38% divides by a rate at which copying failed one trial in five. By the bracketing rule that §6.1 applies to the adapter, copying might reach its lowest failing survey rate, 2.2125 Mpps, which leaves 27%. The effect is real: saturated rates differ by about 55% (3.01 against 1.94) |
| An adapter uses about half the cycles; neither design leads everywhere | Accurate for the fused adapter. The dedicated one uses 77% |
| One kind of NF: 10–12% behind FLASH, 16–29% behind ONVM over AF_XDP, 3–6% ahead earlier | Numbers correct, **misleading at the 16% end**. §6.4 itself gives 25% for that cell, and all four saturated gaps are 26–28%. "Latest sessions" also hides that FLASH was compared once |
| ONVM on the DPDK driver is 1.7–2.1× as fast | Accurate. The latency gap is larger and is not reported (W5) |
| 20 trials, every buffer accounted for, 92.6 ms | Accurate. "Moderate load" is 0.5 to 1.0 Mpps |

No sentence is false.

## 6. Strengths

1. **A real causal experiment.** Six outcomes were written down before the driver flag was changed, three of them new. The one-byte step from 256 to 257 B and the flag give the same answer, trials alternate between settings, and a forwarder without NFs shows the same state in some trials (Table 7).
2. **The backlog diagnosis is elegant.** Rate times delay equals one buffer pool within 1% across ten trials, two programs and a 1.7× range of offered load.
3. **Unusual candour.** The paper reports a registered model that loses to a constant, a replay that favours the competitor, and a drop in its own rate that it cannot explain.
4. **Useful warnings for others.** Tests at 64 and 1518 B miss the copy path, and cycles per packet mostly count polling cores. The data confirm the second: XPM spends 28 to 30 billion cycles per second at every load.
5. **Recovery is tested on hardware with SIGKILL**, with a frame audit after each trial.

## 7. Weaknesses, most important first

### W1. The metric moves more than the effects (§5, Tables 2, 3, 4, 9, 17, Appendix K)
- The paper says PDR moves by up to 55% between sessions. Most of the differences between systems in Tables 2, 3 and 9 are below 30%, with one to three sessions each. No interval that includes session variation appears anywhere. The supplied summary has intervals, all marked "within session only".
- The pass rule is close to a coin toss at the limit. In the two 25–27 December trial files, 15 of 55 first confirmation groups failed (DPDK 24.11 reference runs excluded). Six failed groups were repeated at the same rate, and five of the six then passed 5/5. Yet the 1518-byte adapter, copying, one-kind and reference searches allow no repeat and step down 10%. That one rule produces the 2.624 classifier rate, the 1.836 copying rate, the 2.911 one-NF rate and the −16% in Table 9.
- The search differs between systems being compared. At 1518 B the bracket is 0.5% for XPM and 2.9% for the fused adapter.
- RFC 9971 (MLRsearch) was written for this problem, inconsistent trials in software throughput searches, and is neither used nor cited.
- The paper has a better metric, saturated rate, but uses it selectively. It appears in Table 2 and §6.3 and not in Table 9, where it would replace "16–29%" with a steady 26–28%.

### W2. Section 4 is not a predictive model (§4, §6.3, Appendix B)
- **Equation 1.** With low-load demands the "bound" is below the measured rate by factors of 1.6 to 7.5. With 90%-load demands it is 10.28 Mpps against 3.88. No capacity in the paper is predicted from measured demands.
- **Equation 2.** The held-out test has one informative point. At 250 ns the prediction equals the calibrated baseline. At 400 ns imposed on one core, the ceiling with zero NF demand is 2.50 Mpps, 6.3% from the measurement, against 1.8% for H3. The experiment mostly recovers the delay that was inserted.
- **Equation 3.** Three constants are fitted to the same two days of data, after the data. Only four of 13 checks involve the copying term. The supplied script says an earlier version also had a fixed time per packet and that the data place it anywhere from −54 to 62 ns. The paper does not mention that revision.
- **Equation 3 conflicts with Equation 1, and the paper does not say so.** §2 and §4 put XDP receive work and transmit work on the same interrupt core, so their demands should add. I took the copying demand from the redirect rates and added it to the classifier's demand. That predicts 1.81 Mpps at 192 B and 1.38 at 256 B. The measured values are 2.10 and 1.56. The `min` form fits and the shared-core form does not, so *c* is probably not CPU time on that core. The supplied script computes this value (`shared-core-256`), but the paper never discusses it.
- **The offered explanation of *c* is weak.** *c* is 160 ns per line. The paper's own crossing copies payload that the NIC has just written at no more than 22 ns per line, so "reading this payload from memory" does not explain a sevenfold gap. A window limit fits better: ⌈S/64⌉ is also the number of 64-byte send-queue blocks that a copied frame occupies, and a fixed queue divided by a completion delay gives the same 1/⌈S/64⌉ shape for both programs. Changing the transmit ring size would separate the two.
- **Registered IRQ model.** It loses to a constant on both sets, its demands used the wrong denominator, and eight of its 13 predictions were registered after the session had started. All disclosed, but it means the only pre-registered quantitative model failed.

### W3. The one-kind comparison is unmatched and confounded by an unexplained regression (§6.4, Table 9, Appendix I)
- XPM runs its classifier while both baselines redirect. On the newer kernel the classifier costs XPM 26% of its saturated rate, about the size of the whole gap. Redirect-only XPM exists and was not run. This is the most obvious missing experiment.
- With one ONVM NF at 64 B, XPM fell from 4.21 to 3.234 Mpps between campaigns. With one native NF it fell from 4.67 (Appendix I) to 3.751. The FLASH rate rose slightly, from 4.05 to 4.18. Rebooting the old kernel with the current build would test the obvious suspect.
- The FLASH order may have reversed too. §6.4 says that on 12–13 December only two XPM NFs were compared with one FLASH NF. Appendix I gives one XPM native NF at 4.67 Mpps in that campaign, 15% above FLASH's 4.05. Placement may differ, but the reader should be told.
- The same regression weakens "the kernel path sets the rate". The 35% gain from the simpler XDP program is measured only where the classifier had already dropped from 3.80 to 3.06. Against the older classifier rate, redirect is about 9% faster.

### W4. Controls disagree with the same configuration elsewhere (Table 8, §6.3.2, Tables 4 and 17)
- The control at 128 B and 3.20 Mpps loses 0.002% on 16 December and 5.32% on 19 December. At 3.50 Mpps it loses 2.41% and 0.70% in two experiments on the same day, then 13.4%. The kernel changed between the dates, so date and kernel are confounded.
- On 19 December alone, the same classifier chain at 64 B confirms 2.320, 2.805 and 2.930 Mpps. At 128 B it confirms 2.417, 2.943 and 2.953.
- Table 2 compares saturated rates at different offered loads: 4.2–4.3 Mpps for the adapters and 4.5–4.6 for XPM. The adapters use the repaired AF_XDP PMD, and on that PMD the delivered rate still rises with load, from 4.37 to 4.58 as offered load goes from 4.5 to 5.0 (four NFs, 64 B). Part of the 5–8% lead may be load. The adapters also deliver only 3.8–3.9 Mpps where four ONVM NFs over the same PMD deliver 4.6. The paper attributes such differences to placement but does not test it.

### W5. Two unfavourable items in the data are not in the text
- **Latency and CPU against stock ONVM.** `compact-review-points.csv` holds both at a common load. For one NF at 64 B, XPM's p99 RTT is 35.5 µs against 15.9 (2.2×), with 1.33× the cycles. At 1024 B it is 34.5 against 17.8. At each system's own PDR the cycle ratio at 64 B is 2.8×. §6.4 reports only rates.
- **An apparent failed repeat.** `benchmark-update-values.csv` lists `e3-pacing-loss` of 13.34 to 13.61% beside the 19 December shared control of 13.378% at 3.50 Mpps. This reads as the generator-batching treatment repeated with no effect. Table 8 shows only the 16 December result, 0.700 to 0.016%. If I have read the labels correctly, the non-replication must be reported. If not, please explain them.

### W6. The capacity result describes one chosen layout (§5, §6.3.2)
- Every mixed-chain comparison pins both ports' interrupts to one core. Splitting them takes the classifier chain to 4.26 Mpps at 64 B, above the 4.13 that redirect reaches on the shared core. The paper did not measure redirect with split interrupts, so it does not know the capacity of its own best configuration.
- Kernel busy polling, the usual alternative to an interrupt core, is not evaluated for XPM. The one busy-polling reference reaches 1.03 Mpps, against 3.76 for `xdpsock`, which suggests a configuration problem (Appendix L).

### W7. The motivating chain shows no benefit (§6.2)
- Encryption takes over 40 µs per 1518-byte packet, while the crossing matters only below about 500 ns. The paper measures the two extremes and nothing between, and it did not run the adapters on this chain. The reader cannot tell which real chains fall in the useful range.

### Smaller points
- §1 says XPM leads at 1518 B "in every session". The 20 December replay at 3.675 Mpps has XPM passing three of five and the adapter five of five (Appendix J).
- "The loss-limited rate follows the slow state" is supported by 90–102% of the saturated rate. The ratio is also 91–97% at 384 B and above, where frames are never copied, so it does not separate the two states.
- Errors are relative to the prediction in §6.3.3 and to the measurement in Table 13. Use one definition.
- Hysteresis is claimed by analogy to metastable failure, but load was never lowered within a trial (the paper says so).

## 8. Desk checks

| Check | Result |
|---|---|
| D1 | Pass. Technical content ends on page 20. References and appendices follow, and the call allows an appendix of any length |
| D2 | Pass on the PDF text and the metadata I could read |
| D3 | Pass. §5 names the tools and the tasks |
| D4 | Pass on a sample: [5], [7], [15] and [22] exist and fit their sentences. I did not check all 40 |
| D5 | **Incomplete.** §5 lists what a "planned artifact package" includes but not where it will be hosted |
| D6, D7 | Cannot be judged from the PDF |

## 9. Questions for the authors

1. What does redirect-only XPM confirm, and at what rate does it saturate, on the three chains of Table 9?
2. Does the current build on kernel 6.8.0-138 return to 4.21 and 4.67 Mpps?
3. If copying runs on the shared interrupt core, why do the two XDP programs give the same rate at 256 B? What happens to *c* when the transmit ring is halved or doubled?
4. What is `e3-pacing-loss`, and why is it not in the paper?
5. Why do the adapters saturate about 15% below a four-NF ONVM chain over the same PMD?
6. What is the capacity of the redirect chain with split interrupts, and do the adapters gain as much?
7. How many cores do FLASH, ONVM and XPM each poll with in Table 9, and what are the p99 values?

## 10. Changes most likely to raise the score

1. **Run redirect-only XPM on the chains of Table 9** and on the copying comparison (C4).
2. **Repeat every headline comparison in at least five sessions**, interleaved, on one kernel, with one search rule. Report intervals over sessions. Adopt RFC 9971 or fit loss against rate, and give saturated rates at matched offered loads everywhere (C4).
3. **Turn Equation 3 into a prediction.** Fix *c* now, write down predictions for new ring sizes, another NIC or the adapters, then measure. State the conflict with Equation 1 and test the window explanation (C5).
4. **Bisect the 20–23% regression** between the two kernels (C4, C5).
5. **Add functions costing 100 to 1000 ns per packet**, with transfer, copying and both adapters, to show where sharing pays (C1).
6. **Report the stock ONVM latency and cycles, and the pacing repeat** (C4, C7).
7. **Correct the abstract:** include 128 B, drop "at least", replace 16–29% with a figure that does not depend on the back-off, and cut the number count by half (C6).

## 11. Recommendation

Weak reject. The driver study is good measurement work and could anchor a stronger paper. As submitted, the comparisons rest on a metric that is less stable than the differences it reports, the one-kind comparison lacks an experiment the authors could have run, and the modelling section explains after the fact but does not predict.
