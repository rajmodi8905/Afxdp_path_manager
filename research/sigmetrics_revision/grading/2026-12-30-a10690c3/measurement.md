# Review: XPM, Zero-Copy Interoperability for Heterogeneous Network Function Chains

Reviewer role: measurement and modelling. Paper commit a10690c3. Rubric 1.0. I wrote no part of this paper.
Confidence: 4. I read the whole PDF with its appendices and recomputed numbers from the supplied CSV/JSON inputs.

## Summary

The paper presents a manager that lets OpenNetVM processes and in-process AF_XDP functions share one packet buffer pool, and a measurement study of what limits such chains on one host with one NIC family.
Its best finding is that the mlx5 driver's small-frame transmit copy becomes a persistent slow state at 192 and 256 B, which ends only after one whole buffer pool has drained. The paper confirms this by intervention (driver flag, one extra byte, load steps).
The modelling claim in the abstract is much weaker than it reads, one session of the main comparison is left out of a table that says it holds every session, and the comparison with the adapters uses 9 polled cores against 5 or 7 without offering the adapters the layout that the paper's own data favour.

## Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem | 2.5 | The need is argued by citation (§1). The motivating chain (scan, encrypt, native monitor) shows no benefit at 1518 B: XPM and both adapters carry 20.9 kpps (§6.2). At 64 B the gain is 9%. The fused adapter does the same job with 5 cores instead of 9. |
| C2 Novelty | 3.0 | Permanent pinned mbufs over an AF_XDP UMEM plus owner-tag recovery is a new combination. CNDP already has the shared UMEM, per-frame headers and home pools (§1, §8). The driver copy path and its workaround were known [15, 23]. The persistence result is new. |
| C3 Design | 3.5 | Precise ownership states and boundary guard (§3.2), validation builds, 5,000 randomized kills and 20 hardware kills (§6.6). Hardware crash tests run at 0.5 and 1.0 Mpps only. A native NF crash stops both chains, and the non-deferred drop path can leak a frame (§3.4). |
| C4 Evaluation | 2.5 | Table 3 omits an interleaved session of 29 December in which XPM trails at 64 B. Cores are unmatched (9 against 5 and 7). No adapter layout with split interrupts was tried. One host, one NIC family. In favour: interleaving, repeated sessions, failed groups kept, and every headline number I recomputed from the data matches. |
| C5 Modelling | 3.5 | The slow state is explained causally, confirmed by intervention, and also appears in xdpsock and the fused adapter (§6.3.1). Eq. 3 was not tested on any new packing class. Eq. 4 loses to a constant (App. B). Eq. 1 with measured demands is off by factors of 1.6 to 7.5 (App. M). |
| C6 Presentation | 2.5 | The abstract carries about 20 numbers and three kernel conditions. Table 13 runs off page 33, so its last groups are missing. The failures of the Section 4 model appear only in appendices B, M and S. |
| C7 Integrity | 3.0 | Registered outcomes, failures and exclusions are reported unusually openly. Against that: the omitted session, the truncated Table 13, and an artifact that is only planned (§5). |

Weighted total 2.9. With cap K3 the total is 2.5 (weak reject). Without the cap the verdict is the same.

## Caps

**K3 applies.** The abstract says that a model of the driver's packing, "fixed in advance", predicts its rate within 1.0% at six new sizes. Three conditions are missing:

1. **No new packing class was tested.** The model depends on the frame size only through ⌈S/16⌉. Each of the six sizes shares that value with a size already measured and used to set the two time constants, so the model returns the same number for both:

   | New size (B) | Segments | Known size in the same class (B) | Model for both (Mpps) | Measured earlier at the known size | Difference from the model |
   |---|---|---|---|---|---|
   | 120 | 8 | 128 | 3.152 | 3.191 | +1.2% |
   | 168 | 11 | 176 | 2.719 | 2.695 | −0.9% |
   | 200 | 13 | 208 | 2.167 | 2.173 | +0.3% |
   | 216 | 14 | 224 | 2.167 | 2.177 | +0.4% |
   | 236 | 15 | 232, 240 | 1.978 | 1.990 to 1.997 | +0.6 to +1.0% |
   | 248 | 16 | 256 | 1.576 | 1.601 | +1.6% |

   "Use the rate of the next larger size already measured" therefore gives the same forecast to within 1.6%, with no model. The paper does not say this and reports no such baseline.
2. **The one size in a new class gave no result.** That is 136 B (9 segments). The body says it stays open. The abstract says "six new sizes", not six of seven.
3. **The predicted rate is not the delivered rate.** It is an estimate that subtracts the time spent sending in place, on trials that copy at least half of their frames (App. L). In the 10-second trials of 29 December, the median delivered rate at sizes in the calibration set is 3 to 11% above the model (128 B: 3.50 against 3.15; 208 B: 2.39 against 2.17).

This is a judgement about how the claim reads, not about honesty. One sentence would fix it. The trials at 120 to 248 B are also not in the inputs I was given, so I could not recompute the 1.0%.

**K2 does not apply.** The omitted session (weakness 1) contradicts §6.1 and Table 3, not a sentence of the abstract.
**K4 does not apply.** §6.4 says that a mixed chain over the mlx5 PMD was not built and could beat every chain measured.
**K5 does not apply.** No criterion is at 2.0 or lower.

## The abstract, sentence by sentence

| Claim | Verdict | Evidence |
|---|---|---|
| Unmodified-source ONVM NFs share buffers with native NFs, on a stock kernel | Accurate | §3. "Compatible" carries the single-segment contract. |
| A zero-copy driver can still copy | Accurate, known | [1, 15, 23], attributed in the body. |
| Copying costs 25–61% at 128 to 256 B | Accurate for build 149 | 3.01 of 4.00 and 1.56 of 3.98 Mpps. On build 163, three 128 B trials give 3.49, 3.50 and 4.04 against 4.25, so the median cost there is 18%, not 25%. |
| The state lasts until a pool has drained | Accurate | I find 32.4–32.8 thousand packets served in 11 of 12 trials. The twelfth was still draining. |
| Model within 1.0% at six new sizes | **Misleading** | See K3. |
| Avoiding a copy pays only up to about 460 ns | **Misleading in part** | 462 ns is 1/2.021 Mpps minus 33 ns, computed and not observed. Loss-limited tests only bracket it between 400 and 600 ns. In overload transfer still leads by 10.2% at 600 ns, 6.0% at 800 ns, and 25% with a full scan at 4.6 Mpps offered (12% in the router-chain surveys). "At the loss limit" is missing, and so is the fact that the copy is an unoptimised `memcpy` without prefetching (§6.2). |
| Transfer doubles the rate of copying, adds two thirds with a short scan, nothing with a full scan | **Misleading unless 1518 B carries over from the previous sentence** | 2.00× at 1518 B, 1.65× at 1024, 1.17× at 512, equal at 128, 0.95× at 256 (Table 2). With the classifier the gain at 1518 B is 39–53%. The conclusion says "large frames". The abstract should too. |
| Overloaded XPM delivers 7–9% more in the best layouts | Accurate as worded | I get 7.2 to 9.0% in seven cells. The layout set is unequal (weakness 2). |
| Within 0.1% loss, 5% less to 8% more at 512–1518 B | Accurate | −5.0, −2.7, +5.3 and +8.1%. |
| Up to twice the CPU cycles and every core | Accurate, incomplete | It is a core count: 9 polled cores against 5 (fused) and 7 (dedicated). |
| Leads ONVM by 6–15% and FLASH by 7–25% on the latest kernel | Accurate | +6.2 to +14.8 and +6.8 to +25.0%. Four of the eight ONVM cells are one search step of about 6%. |
| Orders change with the kernel; ONVM on DPDK about twice as fast | Accurate | 6.891/3.234 = 2.13 and 5.512/2.911 = 1.89. |
| Recovers every buffer, resumes after a median of 89 ms | Accurate | 89.2 ms over 5 SIGKILL trials. The body never gives this number. It gives 85 ms over SIGKILL and SIGTERM together. |
| Stock adapter never resumes, 2.2 s with a watchdog | Accurate | 0 of 5, and 2.167 s. Most of the gap is ONVM's one-second polling, which the abstract does not say. |

I call no sentence false.

## Recomputed numbers

| Quantity | Paper | Mine |
|---|---|---|
| Table 2, transfer / copy / adapters at 1518 B | 4.042 / 2.021 / 3.724 | 4.042 / 2.021 / 3.724 |
| Knee at the loss limit | 462 ns | 461.7 ns |
| Eq. 2 at the loss limit, largest error | 0.8% | 0.8% |
| Eq. 2 in overload, largest error, transfer / copying | 3.5 / 7.7% | 3.5 / 7.7% |
| Eq. 2 applied to the adapters in overload | not stated | −13 to −36% from 200 ns on |
| Eq. 3 on 25–26 December, 13 cells | within 3.7% | 3.66% at most, 1.1% mean. A constant gives 21.6% mean, which the paper does not report. |
| Eq. 4, mean absolute error, model / constant | 10.8 / 9.0% and 29.2 / 28.1% | 10.75 / 9.04% and 29.19 / 28.07% |
| Best layouts, overloaded lead | 7–9% | 7.2–9.0% |
| Recovery gap, XPM / adapter with watchdog | 89 or 85 ms / 2.2 s | 89.2 (SIGKILL), 84.6 (all) / 2,167 ms |
| Table 3 leads, sessions 17–18, 19, 27A, 27B | as printed | agree |

## Strengths

1. The copy-state study (§6.3.1) is good measurement work: a one-byte change, a driver flag, counters, latency times rate against the pool size, and load steps that enter and leave the state.
2. Expected outcomes were registered before the trials, and many failures are reported.
3. The paper reports its own losses: kernel bypass is twice as fast, the fused adapter needs about half the cycles, and the classifier result reversed between kernels.
4. Interleaved trials, two rate metrics, and "fail from" rates in Table 2 are better practice than most papers in this area.

## Weaknesses, most important first

**1. Table 3 leaves out a session that disagrees.** Its caption says "in every session", and §6.1 says that it "covers every session with this placement". `december28-trials.csv` holds another one: experiment `local-irq`, 29 December, build 163, with all three systems interleaved and interrupts on CPU 23. At 64 B, XPM confirms 3.561 Mpps and the dedicated adapter 3.723, so XPM trails by 4.4%. At 1518 B it leads by 6.1% (4.073 against 3.840). The 64 B count is therefore 5 of 7 and not 5 of 6. The same configuration confirmed 4.042 Mpps one day earlier. This session also weakens Table 2: the fused adapter passed two 5-second surveys at 3.919 Mpps and 1518 B, the rate from which Table 2 says every adapter trial fails, so "at least 3.1%" is a property of one session. I found no mention of these confirmed rates in the paper.

**2. The adapter comparison is not matched, and a favourable adapter layout was not tried.** Cycles per packet times rate, divided by 3.3 GHz, gives 9.0 polled cores for XPM, 7.0 for the dedicated adapter and 5.0 for the fused one, in every session. The text says that the adapters "leave CPU 29 idle", but the fused adapter leaves four of nine cores idle. The paper's own data show that a separate core for the transmit interrupt raises the 64 B rate of XPM by at least 41% with the classifier (§6.3.2, App. K). Only the adapters could afford that within the nine-core budget, and none of their five layouts has it. "Best core layout that we found for each system" is literally true, but the 7–9% lead may not survive it. §7 advises reporting cycles together with the core budget. §6.1 does not give 5, 7 and 9.

**3. The Section 4 model has little demonstrated predictive value, and the body does not say so.**
- Eq. 3 was tested only inside packing classes already measured (K3). Its two time constants were added after two versions failed, and why there are two is open.
- Eq. 4 is worse than a constant on both sets, with a mean error of 29% on the held-out set. The body says only that Appendix B "applies the operational bound".
- Eq. 1 with measured demands underestimates by factors of 1.6 to 7.5 (App. M). It works only after calibration to the observed rate.
- Eq. 2 past the knee mostly returns the imposed work, as App. M concedes. It misses both adapters by up to 36% in Figure 5, which shows no line for them. The loss-limited comparison was made after the trials.
- The drain time N/(X − λ) is wrong by 1.5 to 3.5 times.

**4. The layout story does not follow its own registered rule.** The registration of the first layout test says that if the adapters gain and XPM then fails to match them, "the lead of XPM over the adapters is a result of their placement, and the paper must say so". Both conditions held: in overload the adapters gained 11–16%, and XPM ended 3% behind. XPM then received a search over eight layouts, added because of that result. The follow-up registration has the same clause for any size at which an adapter leads, and both adapters lead at 512 and 1024 B at the loss limit. §6.1 reports the numbers but never draws the conclusion. The rows that record this failure are among those cut off at the bottom of page 33, although App. E says that Table 13 lists every outcome "including the ones that failed".

**5. Loss-limited rates are too coarse for the ranks drawn from them.** The 8.6% lead at four sizes in Table 2 is one search step, as the text admits. Four of eight ONVM leads in Table 6 are one step of about 6%. A single trial at 0.11% loss moves a result by 10% (1024 B, best layout). The same XPM chain at 64 B confirms 1.76, 3.56, 3.62, 3.94, 3.96 and 4.04 Mpps in different sessions. The paper gives no confidence interval over sessions, and most 28–30 December cells have one session. It cites the search method built for this problem [18] and does not use it.

**6. The copying baseline is weak.** One thread runs `memcpy` without prefetching and takes about 495 ns for 1518 B. In the best layout and at 6.0 Mpps offered, copying delivers 0.003 Mpps for unknown reasons (App. H). The doubling and the 460 ns rule are thus properties of this copy, not of copying.

**7. The recovery comparison mostly measures polling constants.** XPM's build of the library polls every millisecond and the stock one sleeps for a second. A dedicated adapter with the same change is the matched control.

**8. External validity.** One host, one NIC family, one queue. Orders reverse between kernel builds for an unknown reason, and each build is one or a few boots.

## Questions for the authors

1. Why is the 29 December session with interrupts on CPU 23 missing from Table 3?
2. What do the fused and dedicated adapters deliver with the two interrupts on separate cores inside the nine-core budget?
3. What does Eq. 3 predict, and what do you measure, in a packing class that was never calibrated, for example 136 or 144 B at a load where copying persists?
4. How do the results of Eq. 3 compare with using the rate of the nearest size already measured?
5. How much of the 460 ns remains with a prefetching or non-temporal copy, or with two copying threads?
6. What is the adapter's gap if ONVM polls every millisecond?

## Desk checks

| Check | Result |
|---|---|
| D1 | Pass on length: the technical content ends on page 20. Table 13 overflows page 33 and must be fixed. |
| D2 | Pass in the PDF. |
| D3 | Pass (§5). |
| D4 | Pass on a sample: [7], [15], [18] and [23] exist, and [15] supports its sentence. Others not checked. |
| D5 | Fail in the PDF: "planned artifact package", with no hosting location. |
| D6, D7 | Cannot be checked from the PDF. |

## Fixes most likely to raise the score

1. Add the 29 December session to Table 3 and correct "every session", "5 of 6" and "at least 3.1%". (C4, C7)
2. Give the adapters split-interrupt layouts within the same nine cores, and report 5, 7 and 9 polled cores next to every rate. (C4)
3. Test Eq. 3 in an uncalibrated packing class, print the nearest-size baseline, and rewrite the abstract sentence. Until then say "six sizes within packing classes already measured; a seventh gave no result". This removes K3. (C5)
4. State in §4 which parts of the model failed: Eq. 4 against a constant, Eq. 1 with measured demands, and the adapters in Figure 5. (C5, C6)
5. Put "1518-byte" and "at the loss limit" into the copying sentences of the abstract.
6. Break Table 13 across pages, and state the placement conclusion that the registration requires. (C6, C7)
7. Cut the abstract to three findings with one number each.
