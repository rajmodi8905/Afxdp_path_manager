# Review: XPM (paper commit 17a10bc5)

Reviewer role: measurement and modelling. Rubric 1.0. Confidence 4 of 5.
I wrote no part of this paper. I used only `paper.pdf`, `paper.txt`, `pages/`, `data/` and `RUBRIC.md`, plus web checks of the call for papers and of some references.

## Summary

XPM runs OpenNetVM (ONVM) processes and in-process native functions over one AF_XDP packet region, with a frame-ownership protocol, a shutdown audit and restart of failed ONVM functions. The evaluation measures four trivial forwarders against same-build copying, two ONVM-over-AF_XDP adapters, FLASH and kernel-bypass ONVM, and it also tests an operational-law bottleneck model. The disclosure is unusually frank, but the throughput lead over the adapters is not stable across all the comparisons in the paper, the interrupt model fails its only informative held-out test, and the utilisations that feed that model appear to be computed over the wrong time window.

## Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem | 2.5 | §1 opens with a scanner, encryptor and monitor chain. On that chain transfer gives no capacity gain (Table 5: 21.53 against 21.53 kpps at 1518 B, 880.70 against 885.33 at 64 B), and the adapters were not run (§6.3). The need for mixed chains is argued, not shown. Gains appear only with trivial forwarders. |
| C2 Novelty | 2.5 | §1 and §8 say CNDP already has a shared region, a fixed header per frame and home-pool return. The adapter in §6.2 runs the same four stages without copying, at about half the cycles. What remains new is the permanent mbuf per frame plus an audit and recovery that span both runtimes. §7 excludes standalone AF_XDP applications. |
| C3 Design | 3.5 | §3.2–3.4 and Fig. 3 give precise states, invariants and a grace period. There were 20 of 20 recoveries with zero unaccounted frames, and 5,000 fixture attempts. Hardware failures were tested only at 64 B and 0.5–1.0 Mpps, about 13–27% of capacity, and the fixture uses a model of the manager. |
| C4 Evaluation | 2.5 | The 1518-byte lead reverses in the 20 December replay (§6.2). The 53% copying figure comes from a 10% back-off (§6.1). Table 7 has the same problem at 64 B without saying so. Baselines are strong and many limits are disclosed. |
| C5 Modelling | 2.5 | The driver copy-path finding is causal, registered in advance and confirmed by intervention (Table 10). The IRQ model loses to a constant on held-out settings (29.2% against 28.1%, Table 13), and its one claimed success matches a control that the paper itself calls low. |
| C6 Presentation | 3.0 | An expert can follow it. Two kernels, two XDP programs, two search rules and at least six campaigns make the same chain appear at many rates. The abstract carries about 20 numbers. |
| C7 Reproducibility | 3.5 | Derived data regenerate Tables 1, 3, 4, 7, 11 and 13, with failed groups included. Negative results are reported. The artifact is "planned" (§5), and most survey trials behind the first two columns of Table 4 are missing. |

Weighted total 2.7. With cap K3 the total is 2.5 (weak reject).

## Caps

**K3 applies.** The abstract says that at 1518 bytes XPM confirms 6–8% higher rates than the faster adapter "in all three sessions". It omits a fourth comparison that reverses the order.

- On 20 December the two systems alternated at 3.675 Mpps with other interrupts kept off the measurement CPUs. The fused adapter passed 5 of 5 trials and XPM passed 3 of 5 (losses of 0.161% and 0.129% in the two failures).
- So on that day XPM's limit was below 3.675 and the adapter's was at least 3.675. The difference was zero or negative.
- With the session as the unit, three leads of 6.2, 7.5 and 7.9% give 7.2 ± 2.2% (95% t interval). Adding the replay as 0% gives 5.4 ± 5.8%, which includes zero.
- The 17–18 December comparison was not interleaved. The adapter later passes rates 6–7% above its 3.46 on 19, 20 and 25 December.
- The 25 December lead falls from 7.9% to 4.9% if the adapter gets the same search effort. The body says this and the abstract does not.

In fairness, a recheck at 3.96 Mpps favours XPM (5 of 5 against 0 of 5), and I think XPM is probably somewhat faster at this size. The cap is about "all three sessions", which tells the reader that the result never failed to repeat. The abstract's 53% copying figure adds to the concern (see below). A wording change would remove this cap.

K1, K2 and K4 do not apply. The missing mixed chain over the mlx5 driver is disclosed in §6.4. K5 does not apply.

## Abstract, sentence by sentence

| Claim | Verdict | Evidence |
|---|---|---|
| The two kinds use different formats; XPM runs both on an unmodified kernel | Accurate, with a scope limit left out | §7: standalone AF_XDP applications and ONVM functions that need lookup tables are excluded. "Both kinds" means ONVM functions and functions written to XPM's own interface. |
| Frames change owner without payload copies in user space | Accurate | §3.1–3.2. The driver copy path is disclosed. |
| ONVM functions rebuilt from unmodified source | Accurate | §3.6. They need a modified library. |
| 3.75–4.00 Mpps at three sizes in the best of three sessions | Accurate | Recomputed 3.935, 3.754, 4.001. |
| "Comparable to a one-port AF_XDP forwarder without NFs (3.76 Mpps)" | Somewhat misleading | 3.76 is not a ceiling. Surveys tested only 3.38, 3.835 and 4.29 Mpps, so the limit is anywhere in a 12% bracket, while XPM's bracket was 0.5%. In Table 7, four ONVM NFs over AF_XDP reach 4.04 and 4.29 Mpps and FLASH with one NF reaches 4.18 and 4.29. A best of three is compared with a single session. |
| Driver copy path lowers this to 3.08 at 128 B and 1.41 at 256 B | Accurate on cause, loose on numbers | Table 10 confirms the cause. "Best of three sessions" at 128 B is 3.20, not 3.08 (Table 4). |
| 6–8% higher at 1518 B in all three sessions | **Misleading** | See K3. |
| 39–53% more 1518-byte packets than copying | **Misleading at the upper end** | In the second session copying passed 4 of 5 trials at 2.040 Mpps, then the search dropped 10% to 1.836. Against 2.040 the gain is 38%, as §6.1 says. Both sessions support about 38–39%. |
| Separate runtimes cost 1.9× the cycles of a fused adapter | Accurate, but the cause is imprecise | 21.4 against 11.4 thousand cycles. Cycles per second hardly change with load (XPM 28.0–29.7 billion), so this mostly counts polling cores. Against the adapter with one process per stage the ratio is 1.3×. |
| Kernel-bypass ONVM is 2.1× faster with one 64-byte NF | Accurate | 6.891 / 3.234 = 2.13. XPM ran its slower classifier here. |
| Most forwarding loss occurs at the NIC receive queue | Accurate | All 13 lossy runs have ratios of 1.01–1.17. |
| After each of 20 failures every frame is accounted for, median gap 92.6 ms | Accurate | Recomputed. The gap is 51–65 ms for five ONVM-only trials and 85–103 ms for 15 mixed trials, so the pooled median hides two groups. |

I found no false sentence.

## Numbers recomputed

| Quantity | Paper | Recomputed |
|---|---|---|
| XPM redirect at 64 / 128 / 1024 / 1518 B | 3.935 / 3.078 / 3.754 / 4.001 | same |
| Lead over the faster adapter at 1518 B, 25 December | 7.9% | 7.88%; 4.88% with the adapter just below its lowest failing rate |
| Transfer over copying at 1518 B | 39%, 53% | 38.9%, 53.1%; 37.8% against the 2.040 group |
| Cycles at 1518 B, XPM over fused | 1.9× | 1.88× |
| Kernel bypass over XPM, 64 / 1024 B | 2.1× / 1.9× | 2.13× / 1.89× |
| Recovery: gap, reclaim, ready | 92.6, 1.88, 84.0 ms | 92.60, 1.88, 84.04 ms |
| 20 December replay passes | 4, 4, 2, 3 and 3, 0, 5, 5 | same |
| IRQ model error, first and second set | 10.8%, 29.2% | 10.75%, 29.19% |
| Constant predictor error | 9.0%, 28.1% | 9.04%, 28.07% |
| H3 at 1024 B, 250 and 400 ns | 3.201, 2.308 | same |

The reported numbers are faithful to the data. My concerns are about what they mean.

## Strengths

1. **Honest disclosure.** The paper reports the replay that went against it, the failed model, slower results against FLASH and ONVM, two host freezes and the search asymmetry.
2. **The driver copy path (§6.6, Table 10).** Six outcomes were registered, one flag was changed, and one added byte acts as a second control. The bistable behaviour is clear in the data: in the default rate searches, no trial within the limit copies more than 7.6% of frames, and no trial above 3% loss copies less than 98%. The effect also appears in `xdpsock`. This is the best measurement result in the paper and useful to others.
3. **Loss localisation** uses independent counters that agree closely with missing sequence numbers.
4. **Strong baselines**, including a fused adapter that beats XPM on CPU, and a repaired driver for the competitor.
5. **A clear ownership protocol** with an auditable invariant.

## Weaknesses, most important first

### 1. The IRQ model rests on utilisations that look mis-normalised, and its one success is against a bad control (§6.6, Eq. 3, `irq-model-registration.json`)

The demands divide interrupt ticks by all CPU ticks in a snapshot window. That window is longer than the trial by a varying amount.

- For 5-second surveys, interrupt ticks lie between 475 and 497, against a nominal 500. The denominators range from 503 to 649.
- For 30-second confirmations, interrupt ticks lie between 2921 and 2963, against a nominal 3000. The denominators range from 3286 to 3473.
- In the split-layout trial, CPU 22 shows 387 total ticks and CPU 23 shows 526 for the same window, so the two demands (150 and 215 ns) have different time bases.

If the nominal durations are right, the interrupt core was 95–99% busy in every calibration trial, and the threshold u* = 0.88 is mostly idle time around the trial. The paper's own 99.9% occupancy for the shared layout at 3.20 Mpps points the same way. I recomputed Equation 3 with nominal durations:

| Case | Paper's model | Nominal window | Measured |
|---|---|---|---|
| First eight, mean absolute error | 10.8% | 4.6% | |
| Repeating the highest calibration survey rate | | 4.4% | |
| Shared layout, 64 B | 2.41 Mpps | 2.87 Mpps | 2.32 here, 2.81–3.01 in four other runs |
| Split layout, 64 B | 4.09 Mpps | 4.34 Mpps | 4.26 |

Two conclusions follow. First, the claimed agreement for the shared layout (2.41 against 2.32) is with a control that §6.6 itself calls low, and it goes away when the window is corrected. Second, with a core that is always about 98% busy, demand is just 0.98 divided by the rate, so the model repeats the archived rate. It is not a prediction. The sentence "the IRQ stage explains the effect of placement at a fixed frame size" therefore lacks valid support, although the intervention itself does show that placement matters. I infer the window problem from the tick counts, and the authors should check it against the raw snapshots.

### 2. The capacity model predicts little that a trivial rule does not (§4, §6.6)

- Equation 1 is wrong in both directions: 1.6 to 7.5 times too low with low-load demands, and 10.28 against 3.88 Mpps with high-load demands.
- H3 takes the capacity C from the data, so it predicts only the bend. At 250 ns in the held-out test it returns C, the constant baseline. Only the 400 ns point is informative.
- At that point, min(C, 1/W) with no NF demand at all is within 6.0% by the paper's error measure (2.50 against 2.351). At 64 B the same rule is within 7.3%. The model's contribution is one 33 ns term.
- On held-out frame sizes the IRQ model loses to a constant. Its later rescue (3.67 Mpps with the flag off, within 5% of 3.84 and 3.82) does not help either, because the constant 3.52 is also within 4.3%.
- Section 6.6 divides errors by the prediction and Table 13 divides by the measurement. H1's 40% would be 67% on the second scale.

The model does not explain the headline rate, the adapter's 2.36 Mpps at 128 B, or the drop between kernels.

### 3. The throughput claims are finer than the measurement (§5, Tables 1, 3, 4, 7)

- **Replay omitted from the abstract.** See K3.
- **Undisclosed back-off in Table 7.** With one ONVM NF at 64 B, the baseline passes surveys at 4.25 Mpps (2 of 2) and 4.375 (2 of 3). Its first confirmation at 4.2875 loses only 0.03–0.13%, and the search then drops 10% to 3.858. The reported gap of −16% would be about −24% against 4.25, in line with −27% and −29% at 1024 B. The table also shows four NFs faster than one (4.042 against 3.858) with no comment.
- **The baseline probably did not fall.** Section 6.4 says the baseline went from 4.00 to 3.858 Mpps on the later kernel. Its surveys pass at 4.25, so only XPM regressed, by 23%.
- **The same effect at 128 B in Table 1.** Copying failed 0 of 5 at 2.940 Mpps with losses of 0.11–0.28% and was reported at 2.645. At the same offered 2.940 Mpps the two modes deliver 2.935 and 2.939. The 11% gain is almost all search rule. The text explains this only for 1518 B.
- **Five of five is weak evidence.** It shows only that the pass probability exceeds 55% at 95% confidence. No interval appears in the PDF, and the data file labels its own intervals "within session only".
- Table 3 marks repeated groups, which is good. RFC 9971 (MLRsearch) gives a standard way to report this kind of search.

### 4. The same configuration appears at different rates, and controls disagree (Tables 3, 7, 8, 9, Fig. 6)

- The dedicated adapter is four forwarding processes over the repaired PMD: 3.551 and 3.684 Mpps at 64 and 1024 B. Table 7 has four ONVM NFs over the same PMD at 4.042 and 4.287. That gap of 14–16% is larger than any lead claimed at those sizes. It may come from crossing two ports or from an interrupt CPU on another NUMA node, but the paper never compares the two.
- Four ONVM NFs (4.29 Mpps) beat the "forwarder without NFs" (3.76), so 3.76 is not a bare AF_XDP limit.
- ONVM-only XPM fell from 4.21 to 3.234 Mpps (−23%) with no cause found. In Table 3 the classifier costs 21–24% at 64 and 1024 B. The paper does not say which XDP program the December 14–15 campaign and Fig. 6 used. That is the first thing to check.
- At 128 B and 3.50 Mpps the controls in Table 9 lose 2.4%, 0.7% and 13.4%.
- The paper drops the 14–15 December throughput order but keeps that campaign's favourable cache result (53–57% fewer misses).

### 5. The best-supported fixes are not in the headline comparison

Splitting the interrupts raises the 64-byte rate by 41–52%, and one driver flag raises 128 and 192 B to 3.67 Mpps. Neither was tried with the adapters or `xdpsock` searches. So we do not know whether XPM or the adapter is faster on a well-configured host. The adapter's low 128-byte rate is unexplained, and the registration file notes that adapter trials there copied few frames.

### 6. The motivating workload shows no benefit

The capacity of the scan, encrypt and monitor chain is set by the encryptor. Transfer gives no gain and cache changes of a few percent. The abstract does not mention this result. It also omits that XPM is 10–29% slower than FLASH and ONVM on chains of one kind.

### 7. External validity

One host, one NIC family, one queue, 56 flows, fixed frame sizes and trivial NFs. This is disclosed.

## Questions for the authors

1. What are the start and end times of the CPU snapshots relative to each trial? Does u* stay at 0.88 if you use only the measured interval?
2. Which XDP program did the 14–15 December campaign and Fig. 6 use?
3. Why are four ONVM NFs over the same PMD 14–16% faster than the dedicated adapter?
4. How do the adapters perform with split interrupts, and with the driver flag off?
5. What is the `xdpsock` limit with the same 0.5% bracket?
6. How many recoveries were tried above 1.0 Mpps or with frames larger than 64 B?

## Fixes most likely to raise the score

1. **Abstract, no new runs.** Say that a fixed-rate replay favoured the adapter at 1518 B, give 38–39% for copying, and add that the scan and encrypt chain shows no gain. This removes K3.
2. **Analysis, no new runs.** Recompute Equation 3 over the measured interval, compare the shared-layout prediction with all five controls, and report the result whatever it is.
3. **Analysis, no new runs.** Report delivered rate under overload beside PDR. In the 25 December surveys above 5% loss it is steady: about 4.13–4.14 Mpps for XPM and 3.84–3.91 for the fused adapter at 64, 1024 and 1518 B. This is less sensitive to the search and supports XPM better than PDR does.
4. **Table 7.** Mark rates that follow a 10% back-off, or search again with 1% steps.
5. **New runs.** Five or more interleaved sessions at 1518 B with the same search for both systems, analysed with the session as the unit, plus adapters with split interrupts and with the flag off.
6. **Modelling.** Build a model with the copy-path state in it. The enter and leave thresholds (128 and 10 outstanding) suggest a two-state model that could predict the 128, 192 and 256 B limits. That would be a real contribution for this venue.

## Desk checks

| Check | Result |
|---|---|
| D1 length | Pass. Technical content ends on page 20. Appendices are unlimited but should support correctness, and C to F are mostly extra results. |
| D2 anonymity | Pass in the PDF |
| D3 AI disclosure | Pass (§5) |
| D4 references | No problem in the sample I checked: FLASH, Castillon du Perron et al., Gallenmüller et al. and MiddleNet are real. For MiddleNet I did not confirm the venue. |
| D5 artifact declaration | **Incomplete.** §5 lists what is planned but not where it will be released. |
| D6, D7 | Cannot be judged from the PDF |

JSON:

```json
{
  "rubric_version": "1.0",
  "paper_commit": "17a10bc5",
  "reviewer": "measurement and modelling",
  "wrote_any_part_of_paper": false,
  "confidence": 4,
  "scores": {
    "C1": 2.5,
    "C2": 2.5,
    "C3": 3.5,
    "C4": 2.5,
    "C5": 2.5,
    "C6": 3.0,
    "C7": 3.5
  },
  "evidence": {
    "C1": "Sec. 1 motivates a scan/encrypt/monitor chain; Table 5 shows no capacity gain on it (21.53 vs 21.53 kpps at 1518 B) and Sec. 6.3 says the adapters were not run on it. Need is argued, not shown.",
    "C2": "Sec. 1 and 8: CNDP already has shared UMEM, fixed per-frame header and home-pool return; the Sec. 6.2 adapter runs the same four stages without copying. New: permanent mbuf plus audit and recovery across both runtimes.",
    "C3": "Sec. 3.2-3.4 and Fig. 3 give precise states and invariants; 20/20 recoveries with zero unaccounted frames (revision-recovery.csv), but only at 64 B and 0.5-1.0 Mpps.",
    "C4": "Sec. 6.2: the 20 Dec replay reverses the 1518 B lead (adapter 5/5, XPM 3/5 at 3.675 Mpps). Table 1: 53% depends on a 10% back-off (38% otherwise). Table 7: undisclosed back-off, baseline passes surveys at 4.25 but is reported at 3.858 Mpps.",
    "C5": "Table 10: copy-path finding is registered and confirmed by intervention. Table 13: the IRQ model loses to a constant on held-out settings (29.2% vs 28.1%). irq-model-registration.json: utilisations appear diluted by varying snapshot windows (503-649 ticks for 5 s trials).",
    "C6": "An expert can follow it; two kernels, two XDP programs, two search rules and many campaigns give the same chain many rates (Tables 3, 4, 7, 9, 10), and the abstract holds about 20 numbers.",
    "C7": "Derived data regenerate Tables 1, 3, 4, 7, 11 and 13 with failed groups; negative results reported. Artifact is 'planned' (Sec. 5) and most surveys behind the 17-19 Dec columns of Table 4 are missing."
  },
  "caps": [
    {
      "id": "K3",
      "evidence": "Abstract: XPM confirms 6-8% higher rates than the faster adapter at 1518 B 'in all three sessions'. It omits the 20 Dec alternating replay at 3.675 Mpps, where the fused adapter passed 5/5 trials and XPM 3/5 (Sec. 6.2, redirect-replay-points.csv). The 53% copying gain also omits the 10% back-off that Sec. 6.1 says reduces it to 38%."
    }
  ],
  "desk_failures": [
    "D5: Sec. 5 lists the planned artifact but not where it will be released"
  ]
}
```
