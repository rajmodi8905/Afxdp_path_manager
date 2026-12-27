# Review: XPM: Zero-Copy Interoperability for Heterogeneous Network Function Chains

Role: independent PC reviewer, measurement and modelling. Rubric 1.0. Paper commit eabc3bb4.
I did not write any part of this paper. I read no other review. Confidence: 4.
Materials: the 25-page PDF, its text, and the CSV/JSON files in `data/`.

## Summary

XPM runs native AF_XDP functions and rebuilt OpenNetVM (ONVM) secondaries in one chain over a shared UMEM, giving each frame a permanent DPDK mbuf, an owner, and a home pool.
The paper compares it with same-build copying, two ONVM adapter layouts, and several forwarders, and uses utilization-law bounds to discuss NF and interrupt bottlenecks.
The engineering and the driver copy-path finding are good, but the headline rates come from the best of several sessions, the headline adapter comparison used different search rules for the two systems, the interrupt model loses to a constant, and the data files hold unfavourable matched runs that the paper does not report.

## Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem | 2.5 | The introduction motivates a scanner and encryptor feeding a native monitor. Table 5 runs that chain and transfer gives no throughput gain: 660.53 vs 664.00 kpps at 64 B, and 16.15 vs 16.15 at 1518 B. Gains appear only with empty forwarders (Table 1). |
| C2 Novelty | 2.5 | §8 credits CNDP with shared UMEM, a fixed per-frame header, and home-pool return. The new part is the pinned mbuf for ONVM secondaries and recovery across both runtimes. The adapter baseline (§6.2) also runs both kinds of function in one zero-copy chain. |
| C3 Design | 3.5 | §3.2 and Figure 3 give clear states and invariants. Validation builds check every transition. Table 10 reproduces, and all 20 audits balance. Live kills run at only 0.5 and 1.0 Mpps and 64 B, and the audit is at shutdown. |
| C4 Evaluation | 2.0 | Headline claims depend on unstable, unmatched, or selectively reported results. See W1 to W5. |
| C5 Modelling | 2.5 | The registered IRQ model loses to a constant (Table 12: 10.8% vs 9.0%, and 29.2% vs 28.1%). The NF-knee test has one informative held-out point. The driver-flag intervention (Table 9) is a real causal finding. |
| C6 Presentation | 2.5 | Nominally similar configurations have several values with no explanation (Tables 1, 3, 8, §6.6). The abstract holds about 20 numbers. |
| C7 Reproducibility | 2.5 | Every table value I recomputed matches the data, and many negative results are reported. However, §6.4 says a baseline was not repeated while the data hold that baseline. The artifact is "planned". |

Weighted total 2.5 (2.475 before rounding).

## Caps

**K3 applies (maximum 2.5).** Three abstract claims mislead without conditions that the abstract omits.

1. "XPM sustains 3.75–4.00 Mpps at 64, 1024, and 1518 bytes." This is the 25 December session only, the highest of three at all three sizes. Table 4 gives 1.76–3.94, 3.44–3.75, and 3.67–4.00 Mpps. In the 20 December replay, XPM failed the loss limit in 1, 3, and 2 of five trials at only 3.62, 3.58, and 3.675 Mpps (§6.2).
2. "6–8% higher rates than the faster adapter in three sessions." The abstract does not say that the order flips at the other three sizes. It also omits that a fourth session at 1518 B favoured the adapter, 5 of 5 against 3 of 5.
3. "Ownership transfer delivers 39–53% more." This holds with the classifier program, where transfer reaches 2.8–2.9 Mpps. The 4.00 Mpps in the previous sentence uses the redirect program, where copying was never measured.

The body discloses most of this. The abstract does not.

**K1 and K2 were considered and not applied.** The unreported runs in W1 contradict §6.4 and the introduction, but not a sentence in the abstract. The data carry no timestamps for those stages, so I cannot tell whether they predate the text. The authors must answer this before any acceptance.

**K4 does not apply.** The adapter layouts are reasonable baselines, and the old PMD is disclosed. **K5 does not apply.**

## Desk checks

| Check | Result |
|---|---|
| D1 | Pass. The body ends on page 20. Appendices give extra experiments, which the call allows. |
| D2 | Pass on what I could see. No names or identifying links in the text, link targets, or metadata. |
| D3 | Pass. §5 discloses AI use. |
| D4 | Pass on a sample. I confirmed references 3, 5, and 33 by search. I did not check all 34. |
| D5 | Open. §5 lists what will be released but not where. The declaration may be on the submission form. |
| D6, D7 | Cannot be judged from the PDF. |

## Recomputed numbers

| Claim | Recomputed | Result |
|---|---|---|
| Table 3, XPM redirect | 3.935, 3.078, 3.754, 4.001 | Match |
| Transfer over copy, 1518 B | +38.9%, +53.1% | Match |
| XPM over adapter, 1518 B | +6.2%, +7.5%, +7.9% | Match, but see W2 |
| 1.9× cycles per packet | 21,378 / 11,363 = 1.88 | Match, but see W6 |
| Kernel bypass 2.1× and 1.9× | 2.13 and 1.89 | Match, but see W1 |
| Recovery gap | median 92.6 ms, range 50.8–103.5, 20 clean audits | Match |
| Ingress counter ratio | 13 of 56 runs, 1.01–1.17 | Match |
| IRQ model error, first eight | 10.75% vs 9.04% for the constant | Match. Model wins 3 of 8 |
| IRQ model error, last five | 29.19% vs 28.07% for the constant | Match. Model wins 3 of 5 |
| H3 at 1024 B | 3.201 and 2.308; errors 1.1% and 1.8% | Match |
| Six registered copy-path outcomes | All six hold | Match |

## Strengths

- **The copy-path result is the best part of the paper.** The authors name a driver mechanism, register outcomes, flip one flag, and remove the loss (Table 9). The 256 and 257 B contrast is convincing, and xdpsock shows the same state.
- **Unusual candour in the body.** The paper reports a failed registered model, a replay that favours the baseline, a contaminated "held-out" set, and two host freezes.
- **Every adapter acquisition is shown** (Table 4), and the trial-level data reproduce the tables.
- **The frame-ownership protocol is clear** and tested by fault injection.
- **The xdpsock comparison is broadly fair.** Past saturation, xdpsock delivers 4.16–4.31 Mpps at 64, 1024, and 1518 B, and XPM about 4.0–4.2. "Comparable" is reasonable for the ceiling.

## Weaknesses, most important first

**W1. Unfavourable matched runs are in the data but not in the paper (§6.4, §1).**
§6.4 says of the repaired-PMD baseline: "We did not repeat" it on the later kernel. `review3-reference-trials.csv` contains it, in stages `onvm-pmd-1nf` and `onvm-pmd-4nf`. The same file supplies Table 7 entries (busy-polling PMD, 9.187 for mlx5, 3.274 for xdpsock). I read `onvm` as XPM and `onvm-af-xdp` as ONVM over the PMD, because `onvm` matches the paper's XPM rate.

| Confirmed rate (Mpps) | XPM | Other system | XPM relative |
|---|---|---|---|
| 1 ONVM NF, 64 B | 3.234 | 3.858 (ONVM on AF_XDP PMD) | −16% |
| 1 ONVM NF, 1024 B | 3.234 | 4.410 | −27% |
| 4 ONVM NFs, 64 B | 3.234 | 4.042 | −20% |
| 4 ONVM NFs, 1024 B | 3.062 | 4.287 | −29% |
| 1 native NF, 64 B | 3.752 | 4.180 (FLASH) | −10% |
| 1 native NF, 1024 B | 3.752 | 4.287 (FLASH) | −13% |

- §6.4 prints the opposite sign for ONVM (XPM 1.04–1.06× the baseline). It withdraws the ranking but does not say that newer data reverse it.
- §6.4 reports FLASH as nearly equal (4.05 vs 3.96) from separate campaigns, although a matched run exists with a larger gap.
- §1 says keeping the Linux driver "costs about half" the bypass rate. On that driver, the PMD baseline reaches 56% of bypass at 64 B and 80% at 1024 B. Much of the gap therefore belongs to XPM's ONVM path, not to the driver.

**W2. The headline adapter comparison did not use one search rule (§5, §6.2, Table 3).**
§5 says rules are the same for every system within a comparison, and that the 1518 B comparison used at most five new survey rates. The trial file shows otherwise. XPM redirect used nine survey rates and stopped with a bracket of 4.083–4.104 Mpps (0.5% wide). The fused adapter used five and stopped at 3.784–3.893 (2.9% wide). The adapter estimate is therefore biased down by up to about 3%, against a claimed lead of 7.9%. This is the 25 December point behind "6–8% in three sessions".

**W3. The same configuration does not reproduce, and the spread exceeds the claimed effects.**
- XPM redirect over three sessions has a coefficient of variation of 4.3% at 1024 B, 4.6% at 1518 B, and 19.5% at 128 B.
- Classifier transfer at 1518 B on 25 December is 2.811 in Table 1 and 2.624 in Table 3, a 7% gap for nominally the same setup. That equals the claimed adapter lead.
- On 19 December, classifier transfer at 128 B is 2.953 in Table 1. The adapter session that day gave 2.417, which is only in the data file.
- Three wins in three sessions at one size, chosen from four, is weak evidence. The paired gap at 1518 B is consistent (0.21–0.29 Mpps), but the replay reverses it.
- `single-queue-summary.csv` labels its intervals "within session only". Tables 1, 3, and 4 print no interval at all.

**W4. The controls of the interrupt experiment disagree with each other and with the rest of the paper (§6.6, Table 8).**
- At 128 B and 3.50 Mpps, the three controls lose 2.4%, 0.7%, and 13.4%. At 3.20 Mpps, the two controls lose 0.002% and 5.3%. "Each intervention has its own control" does not explain a spread this large.
- The shared-IRQ control at 64 B confirms 2.320 Mpps. Tables 1, 3, and 11 give 2.81–3.01 for the classifier. Table 4 gives 3.62 and 3.94 for redirect, apart from the 1.76 search artifact. The paper does not name the XDP program used here.
- Against 2.93–3.01 Mpps, the split layout's 4.260 is a gain of about 42–45%, not 84%.
- At 128 B the gain is 4.4% (2.943 to 3.072) in one session, below the session noise. "Raises the confirmed rate at all three sizes" is not established at 128 B.

**W5. Search and retry rules shape the reported numbers (§5).**
- The adapter comparison retries a group that passes 3 or 4 of 5 trials. If each trial passes with probability 0.8, this raises acceptance from 33% to 53%. XPM's headline 64 and 128 B rates each needed the retry (Table 3, †).
- The copying comparison has no retry. Copying at 1518 B passed 4 of 5 at 2.040 Mpps and was cut 10% to 1.836. At 2.040 the gain is 38%, not 53%, so the upper end of "39–53%" is largely a backoff artifact.
- Many values are grid points. xdpsock is 3.758 at three sizes because each search stopped between 3.835 and 4.290. Table 1 shows 2.94 four times for the same reason.
- Loss is not monotone in load here (one 5 s trial set the 1.76 Mpps result). RFC 9971 (MLRsearch) covers this problem and should be used or discussed.

**W6. "CPU cycles per packet" measures how many cores poll, not work (abstract, §6.2, Tables 2 and 3).**
Cycles per packet times rate is constant for XPM redirect: 28.0–28.3 Gcycles/s at all four sizes, and 28.1 in the 19 December data at a different load. The fused adapter is constant at 14.9–15.2. The 1.9× is the ratio of polling cores, and it holds at any common load. The same effect makes the ±0.6% in Table 2 uninformative. SIGMETRICS readers will expect service demand here, which §4 defines but this comparison does not use.

**W7. The interrupt model has little predictive content (§4, §6.6, Appendix B).**
- Demand is utilization divided by rate, taken from trials close to the capacity being predicted. The prediction is then the trial rate times u*/U. For the 64 B split layout, the calibration trial ran at 4.347 Mpps, and 98% of that is exactly the confirmed 4.260. The model gives 4.09, which is worse.
- Repeating the archived rate of the same configuration gives a mean error of 7.8% on the first eight points. The model gives 10.8%. The paper omits this baseline.
- Calibration trials have interrupt utilization from 0.74 to 0.99, so one threshold of 0.88 cannot fit. At 128 B with redirect it is 0.74–0.76, so the assumed bottleneck was not binding.
- The same model predicts 3.02 Mpps for 64 B classifier (Table 12) and 2.41 for the 64 B shared layout (§6.6). Both match their own measurement, so the fitted demands absorb whatever differs between setups.
- With the copy path off, "within 5%" of the prediction is no better than the constant, which is 4.3% off.

**W8. The NF-knee test is close to true by construction (§6.6, Figure 7).**
- Past the knee, the imposed delay is 90–92% of NF demand. Setting NF demand to zero gives errors of at most 7.3%, against 3.1% for H3. This simple baseline is not reported.
- The held-out 250 ns point lies before the predicted knee (about 279 ns), so H3 there equals the calibrated constant. Only the 400 ns point tests the model.
- §6.6 divides errors by the prediction, and Appendix B divides by the measurement. On the Appendix B basis, H1's worst error is 67%, not 40%.
- The unperturbed 1024 B baseline is 3.20 Mpps. Figure 6 shows about 3.9–4.3 for two native NFs. This is not explained.

**W9. The loss diagnosis is workload-specific (abstract, §6.3, §6.6).**
"Most observed loss occurs at the NIC receive queue" holds for O2A forwarding. In the scan-encrypt-monitor workload, all 12 overloaded runs lose packets between two NFs. The abstract should say "in forwarding".

**W10. Scope.** One host, one NIC family, one queue, two kernels, and 30 s trials. §6.5 and Figure 6 report absolute rates without repeating the §6.4 warning that ONVM rates from the earlier kernel do not carry over.

## Questions for the authors

1. When were the `onvm-pmd-*` and `flash-native` stages run, and why does §6.4 not report them?
2. Why did XPM redirect and the fused adapter use different search rules at 1518 B on 25 December? What is the lead with the same rule?
3. Which XDP program did the interrupt-placement experiment use, and why is its 64 B control 2.32 Mpps?
4. What differs between the classifier runs in Tables 1 and 3 at 1518 B?
5. What does copying achieve with the redirect-only program?
6. What is per-packet service demand, excluding empty polls, for XPM and the fused adapter at a common load?
7. The 20 December file has two IRQ-isolation settings, and §6.2 reports one. At 64 B without isolation, XPM passes 1 of 3 and the adapter 3 of 3. Why is this omitted?

## Fixes most likely to raise the score

1. Report the matched ONVM-PMD and FLASH runs, correct §6.4 and the "costs about half" sentence in §1, and explain the ONVM-path regression.
2. Rewrite the abstract with between-session ranges and the conditions listed under K3. This removes the cap.
3. Rerun the adapter and copying comparisons with one search rule, interleaved, over at least five sessions, and report session-level intervals.
4. Repeat the interrupt split over several sessions, with a control that agrees with Table 3.
5. Replace cycles per packet with service demand, or call it the number of polling cores.
6. Either add a copy-path term to the model and predict new cases against the archived-rate baseline, or drop the IRQ model and lead with the copy-path finding.

## Machine-readable scores

See `measurement.json`.
