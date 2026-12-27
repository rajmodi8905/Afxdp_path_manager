# Review of the revised version: XPM (paper commit b38c5dde)

Reviewer role: measurement and modelling. Rubric 1.0. Confidence 4 of 5. I wrote no part of this paper.
The `data/` folder is identical to the one I had before, so all changes are in the text. I read the listed sections again in full and compared the rest with the earlier version line by line.

## Summary

XPM runs OpenNetVM (ONVM) processes and in-process native functions over one AF_XDP packet region, with an ownership protocol, a shutdown audit and restart of failed ONVM functions. The revision now says in the abstract that the 1518-byte lead over the adapters is not confirmed by every fixed-rate test, discloses several rates that were lowered by the search rule, and withdraws most of the weight it had put on the interrupt model. The evidence itself is unchanged: XPM has no general throughput advantage over a simpler adapter, no gain on its motivating workload, and a model that does not beat a constant on held-out settings.

## Scores

| Criterion | Before | Now | Evidence |
|---|---|---|---|
| C1 Problem | 2.5 | 2.5 | §1 now admits that transfer adds no capacity on the motivating chain (Table 5). That is honest, but it is still a motivating case without a benefit, and the adapters were not run on it. |
| C2 Novelty | 2.5 | 2.5 | §8 now adds that the DPDK driver has taken custom XDP programs and shared packet memory since 20.11. That weakens one claimed advantage of XPM (§1, §6.2). The mbuf per frame plus audit and recovery across both runtimes remains new. |
| C3 Design | 3.5 | 3.5 | Same protocol and same 20 of 20 recoveries, at 64 B and at most 1.0 Mpps. §6.7 now states that a native NF failure is outside the fault model. |
| C4 Evaluation | 2.5 | **3.0** | The abstract's main overclaim is corrected and two undisclosed back-offs are now in the text (§6.1, §6.4). Strong baselines, one platform, disclosed limits. Some search artefacts and one unmatched comparison remain. |
| C5 Modelling | 2.5 | 2.5 | The IRQ model is now called weak evidence, which is right. It still does not beat a constant on held-out settings with either accounting (Appendix B). The copy-path finding is unchanged and good (Table 10). |
| C6 Presentation | 3.0 | 3.0 | An expert can follow it. §6.6 now gives predictions and withdraws them in the same paragraph. |
| C7 Reproducibility | 3.5 | 3.5 | More adverse results are stated. The artifact is still only planned. |

Weighted total 2.8. No cap. Total 2.8 (weak reject).

**Why only C4 moved.** The rubric lets wording move C4 when it corrects an overclaim. The abstract's claim about "all three sessions" was one, and the two hidden back-offs were the other reason for my 2.5. Both are now stated. I did not go above 3.0 because no headline claim gained new evidence.

**Why C5 did not move.** The corrected shared-layout figure (2.87 Mpps against 2.81–3.01 in four other runs) is a small point in the model's favour. But it is retrospective, it is one point, and the authors themselves limit the model to description. That is still between "descriptive, with useful diagnosis" and "causal finding confirmed by intervention".

## Caps

**None applies.**

**K3, lead over the adapters: no longer applies.** The abstract now says "fixed-rate replays are mixed". That matches the data: at 3.675 Mpps the adapter passed 5 of 5 and XPM 3 of 5, and at 3.96 Mpps XPM passed 5 of 5 and the adapter 0 of 5.

**K3, copying ("39–53% more"): considered, not applied.** The upper end exists only because the search dropped 10% after copying passed 4 of 5 trials at 2.040 Mpps. The abstract does not say so. The sentence overstates the size. But the lower end is right in both sessions (38.9% and 37.8%), so a reader still reaches the correct conclusion, that transfer gives a large gain for 1518-byte forwarding. I judge it misleading at one end but not materially misleading. This is close, and the fix is to write "about 38–39%".

K1, K2 and K4 do not apply. K5 does not apply, because no criterion is at 2.0 or lower.

## Status of earlier findings

| Earlier finding | Status | Now |
|---|---|---|
| Abstract hid the replay at 1518 B | **Fixed** | "Fixed-rate replays are mixed". The conclusion still says the lead "repeats in every acquisition" without this. |
| 53% copying gain comes from back-off | **Not fixed** | §6.1 still explains it, the abstract is unchanged. |
| 3.76 Mpps is not a ceiling for AF_XDP | **Not fixed** | Four ONVM NFs reach 4.04 and 4.29, FLASH 4.18 and 4.29 (Table 7). Not mentioned beside the claim. |
| "Best of three" at 128 B is 3.20, not 3.08 | **Not fixed** | Table 4 against the abstract. |
| IRQ demands use the wrong window | **Mostly fixed** | §6.6 explains it and gives corrected values. One statement is wrong, see new finding 1. |
| IRQ model validated against a low control | **Fixed** | Called weak evidence, and the four other measurements are given. |
| After-the-fact rescue of the 128 and 192 B predictions | **Fixed** | Removed. |
| Capacity model adds little over trivial rules | **Not fixed** | Same text. Only the 400 ns held-out point is informative, and min(C, 1/W) is within 6% there. |
| Two error definitions (§6.6 and Table 13) | **Not fixed** | Same text. |
| Hidden back-off, one ONVM NF at 64 B | **Partly fixed** | §6.4 gives the 25% figure. Table 7, §6.4 and §1 still say 16%. |
| "The baseline also fell" on the later kernel | **Fixed** | Now "the baseline may not have changed". |
| Hidden back-off, 128 B copying | **Fixed** | §6.1 says most of the gain comes from the search. |
| 1024 B kernel-bypass ratio | **Fixed** (I had not listed it) | 1.7× is given beside 1.9×. |
| XDP program of the 14–15 December campaign | **Partly fixed** | "Classifier in both campaigns" is stated for the one-NF chain, not for Fig. 6. |
| Dedicated adapter 14–16% behind four ONVM NFs over the same driver | **Not fixed** | Tables 3 and 7, no comment. |
| Favourable cache result kept from a campaign whose throughput order was dropped | **Not fixed** | §6.4. |
| Split interrupts and the driver flag not tried on the adapters | **Not fixed** | §6.6. |
| Motivating workload shows no gain | **Fixed as disclosure** | Stated in §1 and §9, still not in the abstract. |
| No session-level uncertainty | **Not fixed** | No interval in the PDF. |
| D5, where the artifact will be released | **Not fixed** | §5. |

## New findings in the revision

1. **One statement about the time window is wrong (§6.6).** The text says the snapshot totals "exceed the trial length". For the egress interrupt core in the split-layout trial the total is 387 ticks, less than the nominal 500 of a 5-second trial. That error goes the other way: it raised the egress demand from 116 to 150 ns. The corrected results are right, but the explanation covers only the ingress core.
2. **The corrected split-layout figure is circular (§6.6).** The 4.35 Mpps "prediction" is the survey rate that was used for calibration (4.347 Mpps), because the ingress core was 98% busy there. Only the 2.87 Mpps figure combines two demands. The paper should say this.
3. **Appendix B now gives a misleading ranking.** It puts the corrected error of 4.6% after 7.8% for repeating the archived rate and 9.0% for the constant, so the corrected model appears to win. Repeating the highest calibration survey rate gives 4.4%, which is slightly better than the model, and that figure is missing. §6.6 still says the archived rate "beats the model", which is true only for the uncorrected version.
4. **The corrected held-out result needs one more sentence.** 28.1% is the same as the constant's 28.1%. The mix of errors also changes: about +67% and +52% at 192 B, and −12% for redirect at 384 B, where the registered error was −4%.
5. **The new novelty text conflicts with older text.** §8 says the DPDK driver has accepted custom XDP programs since 20.11. §1 and §6.2 still present the choice of XDP program as a benefit of XPM's direct control. The adapter could offer it with a newer driver.
6. **"Classifier in both campaigns" opens a question.** With the same program, the one-NF chain fell from 4.21 to 3.234 Mpps between kernels. The classifier may therefore be costly only on the later kernel. That affects Table 1, Table 7 and the choice of redirect-only for the headline. The paper says the cause is unknown.

## Numbers checked

| New or changed number | Paper | Recomputed |
|---|---|---|
| Interrupt core busy in shared-layout calibration | 95–99% | 95.0–99.4% |
| Corrected predictions, shared and split | 2.87, 4.35 | 2.870, 4.345 |
| Corrected model error, first and second set | 4.6%, 28.1% | 4.59%, 28.10% |
| XPM against the baseline's first confirmation, one NF at 64 B | 25% slower | 24.6% |
| Losses in that group | three of five, up to 0.13% | 0.115, 0.126, 0.126% |
| Kernel bypass at 1024 B against 3.234 Mpps | 1.7× | 1.70× |
| Failed trials before the 1024 B back-off | one | one (0.372%) |
| 128 B copying before back-off | 2.940 Mpps | 2.940, 0 of 5 passed, losses 0.11–0.28% |

All match. I also confirmed in the DPDK 20.11 documentation that the driver has the `xdp_prog` and `shared_umem` options.

## Abstract, sentence by sentence

| Claim | Verdict | Note |
|---|---|---|
| Two kinds of functions, different formats; XPM runs both on an unmodified kernel | Accurate, scope limit left out | §7 excludes standalone AF_XDP applications and ONVM functions that need lookup tables. |
| Frames change owner without payload copies in user space | Accurate | |
| Rebuilt from unmodified source; in-process native interface | Accurate | |
| 3.75–4.00 Mpps at three sizes, best of three sessions | Accurate | The new wording says what the four functions are. |
| Comparable to a one-port AF_XDP forwarder (3.76 Mpps) | Somewhat misleading | Other AF_XDP systems in Table 7 are faster, and this limit is bracketed only to 12%. |
| Driver copy path lowers this to 3.08 and 1.41 Mpps | Accurate on cause | Best of three at 128 B is 3.20. |
| 6–8% higher at 1518 B in all three sessions, replays mixed, order changes elsewhere | **Accurate now** | |
| 39–53% more 1518-byte packets than copying | **Misleading at the upper end** | About 38–39% is supported. |
| Separate runtimes cost 1.9× the cycles of a fused adapter | Accurate | Mostly counts polling cores. 1.3× against one process per stage. |
| Kernel-bypass ONVM 2.1× faster with one 64-byte NF | Accurate | |
| Most forwarding loss is at the NIC receive queue | Accurate | |
| Every frame accounted for after 20 failures, median gap 92.6 ms | Accurate | |

No sentence is false.

## Strengths

1. The revision accepts criticism in the text where it hurts the paper: the interrupt model, the motivating workload and the rates lowered by the search.
2. The driver copy-path study, with registered outcomes and an intervention, is still the best result.
3. Loss localisation with independent counters.
4. Strong baselines, including one that beats XPM on CPU.
5. A precise ownership protocol with an audit.

## Remaining weaknesses, most important first

1. **No demonstrated benefit where it matters.** There is no gain on the motivating chain (Table 5), no general throughput advantage over the adapter (§6.2) and 1.9× its cycles. What is left is function: separate interfaces, audit and restart. These are not compared with the adapter.
2. **The modelling contribution is thin (§4, §6.6, Appendix B).** Equation 1 misses by 1.6–7.5 times one way and 2.6 times the other. The IRQ model ties with a constant on held-out settings. The capacity test has one informative held-out point.
3. **Differences are finer than the search (Tables 1 and 7, §1, abstract).** 53% and −16% are known search artefacts and still stand in prominent places. Table 7 shows four NFs faster than one without comment. No session-level interval is given.
4. **Unexplained differences between similar configurations.** The dedicated adapter is 14–16% behind four ONVM NFs over the same driver, and XPM alone lost 23% between kernels. Both exceed most of the effects claimed.
5. **The best-supported fixes are missing from the headline comparison.** Split interrupts add 41–52% at 64 B and the driver flag brings 128 and 192 B to 3.67 Mpps, but the adapters were not tested with either.

## Questions for the authors

1. Which XDP program does Fig. 6 use, and does the classifier cost the same on both kernels?
2. Why are four ONVM NFs over the same driver 14–16% faster than the dedicated adapter?
3. How do the adapters perform with split interrupts, and with the driver flag off?
4. What does the adapter do when one of its processes fails? This is where XPM could show a clear advantage.

## Fixes most likely to raise the score

1. **Text only.** Write "about 38–39%" in the abstract, "20–29%" in §1 and §6.4 with a mark in Table 7, and the replay in the conclusion. Fix new findings 1 to 3.
2. **Analysis only.** Report delivered rate under overload beside the confirmed rates. On 25 December it is steady, about 4.13–4.14 Mpps for XPM and 3.84–3.91 for the fused adapter at 64, 1024 and 1518 B.
3. **New runs.** Compare failure handling with the adapter. Run five or more interleaved sessions at 1518 B with equal search and analyse them by session. Test the adapters with split interrupts and with the flag off.
4. **Modelling.** Model the copy path as two states with its thresholds of 128 and 10 outstanding frames, and predict the 128, 192 and 256 B limits.

## Desk checks

D1, D2 and D3 pass. D4: the new reference [26] exists and supports its sentence. D5 is incomplete, because §5 does not say where the artifact will be released. D6 and D7 cannot be judged from the PDF.

JSON:

```json
{
  "rubric_version": "1.0",
  "paper_commit": "b38c5dde",
  "reviewer": "measurement and modelling",
  "wrote_any_part_of_paper": false,
  "confidence": 4,
  "scores": {
    "C1": 2.5,
    "C2": 2.5,
    "C3": 3.5,
    "C4": 3.0,
    "C5": 2.5,
    "C6": 3.0,
    "C7": 3.5
  },
  "evidence": {
    "C1": "Sec. 1 now says transfer adds no capacity on the scan/encrypt/monitor chain that motivates the paper (Table 5: 21.53 vs 21.53 kpps). The adapters were still not run on it, and the need for mixed chains is argued, not shown.",
    "C2": "Sec. 8: CNDP has shared UMEM, a fixed header per frame and home-pool return, and the PMD has taken custom XDP programs and shared a UMEM since DPDK 20.11. The adapter runs the same four stages. New: permanent mbuf plus audit and recovery across both runtimes.",
    "C3": "Sec. 3.2-3.4 and Fig. 3 give precise states and invariants; 20/20 recoveries with zero unaccounted frames, but only at 64 B and 0.5-1.0 Mpps. Sec. 6.7 now states that a native NF failure is outside the fault model.",
    "C4": "The abstract now says fixed-rate replays are mixed, which matches Sec. 6.2 and Appendix A. Sec. 6.1 and 6.4 now disclose the 128 B, 1-NF and 1024 B back-offs. Remaining: 53% in the abstract and -16% in Sec. 1 still come from back-off; one host; adapter vs 4-NF ONVM mismatch (Tables 3 and 7) is not discussed.",
    "C5": "Table 10: copy-path finding is registered and confirmed by intervention. Sec. 6.6 now calls the IRQ predictions weak evidence and uses the stage only to describe placement. On held-out settings the model does not beat a constant with either accounting (29.2% or 28.1% vs 28.1%, Appendix B).",
    "C6": "An expert can follow it. Sec. 6.6 gives predictions and then withdraws them in the same paragraph; two kernels, XDP programs and search rules still give one chain many rates; the abstract holds about 20 numbers.",
    "C7": "Derived data regenerate Tables 1, 3, 4, 7, 11 and 13 with failed groups; more adverse results are now stated in the text. Artifact is still 'planned' (Sec. 5) with no location, and most surveys behind the 17-19 Dec columns of Table 4 are missing."
  },
  "caps": [],
  "desk_failures": [
    "D5: Sec. 5 lists the planned artifact but not where it will be released"
  ]
}
```
