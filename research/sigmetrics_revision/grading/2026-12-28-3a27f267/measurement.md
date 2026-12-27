# Review: XPM, zero-copy interoperability for heterogeneous network function chains

Reviewer role: measurement and modelling. Rubric version 1.0. Paper commit 3a27f267.
Involvement: I did not write or edit any part of this paper.
Confidence: 4 of 5.
Read: all 27 pages with appendices, and all files in `data/`. No earlier review or score was opened.

## Summary

XPM is a user-space manager that lets rebuilt OpenNetVM (ONVM) processes and in-process AF_XDP functions share one packet region, with frame-ownership tracking and recovery after an ONVM process dies. The evaluation, on one host and one NIC, finds that the kernel receive and interrupt path limits forwarding, that the mlx5 driver falls into a slow copying state for frames up to 256 B, that avoiding a payload copy helps only when the copy is the bottleneck, and that simpler designs cost about half the CPU. The reporting is candid and the driver finding is good, but the models are fitted after the fact or fail their registered tests, the same configurations differ by 20 to 29% between campaigns without a cause, and one abstract sentence understates the cost of XPM by about half.

## Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem and significance | 2.5 | The scenario is plausible, but the need is argued, not shown (§1, §2). In the motivating scan, encrypt and monitor chain, ownership transfer gives no capacity gain (Table 6), and the adapters were not run on it (§6.2). Supervised recovery is the remaining benefit, and the authors say it could be added to an adapter (§6.1). |
| C2 Novelty | 3.0 | Permanent DPDK mbufs bound to AF_XDP frames, plus an audit across both runtimes, is a new combination. CNDP already has shared UMEM, per-frame headers and home-pool return (§8). The persistent mlx5 copying state is a real new finding (Table 7). |
| C3 Design and correctness | 3.5 | Precise ownership states and invariants (§3.2, Figure 3), 20 hardware kills with zero unaccounted frames (recomputed from `revision-recovery.csv`), 5,000 randomised fixture attempts. Kills run at 0.5 to 1.0 Mpps only, the fixture uses a model of the manager, and a native NF crash stops everything (§6.6). |
| C4 Evaluation soundness | 2.5 | Many repeats and full search logs. But single-kind comparisons use unmatched XDP programs and reversed between campaigns (§6.4), identical configurations drift 20 to 29% between campaigns, saturated comparisons rest on two 5 s trials per cell in one session, and §5 states a completeness that §6.1 does not deliver. |
| C5 Modelling and insight | 3.0 | The copy path is a causal explanation confirmed by a registered intervention (Table 7). Equation 3 is post hoc with four informative checks. The registered interrupt model loses to a constant (Table 13). The added-work model passes two held-out points but mostly measures the imposed delay (§6.3.3). |
| C6 Presentation | 3.0 | Honest and well organised by question, but dense. Rates for one chain appear at many values across sections, and the reader must track kernel, program, session and search rule to compare any two. |
| C7 Reproducibility and integrity | 3.0 | Negative results and failed predictions are reported. The artifact is "planned" (§5). The inputs hold trial rows for the 25 to 27 December campaigns, but only summary values for Tables 6, 8, 14, 15 and 16, and no data for Table 5, Figure 7 at 64 B or Figure 8. |

Weighted total before caps: 2.9 (2.85 before rounding).

## Caps

**K3 applies (2.5).** The abstract says that on single-kind chains XPM "is 10–29% slower than frameworks built for that kind". That range holds only when ONVM is made to run over AF_XDP. ONVM on its ordinary DPDK driver delivers 6.891 and 5.512 Mpps against 3.234 and 2.911 for XPM (§6.4, recomputed from `confirmation-trials.csv`). XPM is then 53% and 47% slower, or 41% slower if the better 1024 B XPM rate is used. ONVM over its own driver is the framework built for that kind of NF. The introduction states the factor of two and the abstract does not. Adding "over AF_XDP" and the factor of two would remove this cap.

I considered and rejected K2 (no abstract sentence is false and the body does not hide the contradiction), K4 (the missing mixed chain over the mlx5 driver is disclosed in §6.4) and K5 (no criterion is at 2.0 or below).

## Desk checks

| Check | Result |
|---|---|
| D1 | Pass. Technical content ends on page 20, then references, then appendices, which the call allows without a length limit. Appendices A to F hold results as well as support, so the authors should check they fit the call's stated purpose for appendices. |
| D2 | Pass on the PDF text and metadata. |
| D3 | Pass. AI use is disclosed in §5. |
| D4 | Pass on the sample I checked: FLASH, MiddleNet, the ICC 2024 AF_XDP delay paper and the mlx5 commit exist. I read the Linux 6.8 driver header, and the thresholds in §6.3.1 (128, 10, 256 B with FCS) are right. |
| D5 | Fail as written. §5 lists what a "planned" package includes, but not where it will be released. |
| D6, D7 | Cannot be judged from the PDF. |

## What I recomputed

| Quantity | Paper | Mine | Source |
|---|---|---|---|
| Saturated redirect rate at 64, 384, 768, 1024, 1518 B | 4.11–4.15 | 4.131, 4.146, 4.111, 4.141, 4.131 (two trials each) | `confirmation-trials.csv` |
| Saturated 256 B rate and loss of capacity | 1.56, 62% | 1.560, 62% | `egress-inline-trials.csv` |
| Equation 3, 13 check cells | within 3.7% | maximum 3.66%, mean 1.16% | supplied script, rerun |
| Interrupt model error, two sets | 10.8%, 29.2% | 10.75%, 29.19% | `irq-model-scores.csv` |
| Constant predictor, two sets | 9.0%, 28.1% | 9.04%, 28.07% | same |
| Transfer gain at 1518 B | 39%, 38% | 38.9%, and 37.8% against 2.040 or 53% against the confirmed 1.836 | `confirmation-trials.csv` |
| Cycles, XPM over fused adapter at 1518 B | 1.9 | 1.88 (21,378 over 11,363) | `compact-review-points.csv` |
| Saturated xdpsock | 4.23–4.29 | XPM is 2.4, 2.3 and 3.6% below | `hardware-reference-points.csv` |
| Four-NF ONVM over AF_XDP, saturated | 4.6 | 4.575 and 4.604 (two trials each) | `review3-reference-trials.csv` |
| Receive gap | 92.6 (50.8–103.5) ms | 92.6 (50.8–103.5) ms, zero frames unaccounted in 20 | `revision-recovery.csv` |

The arithmetic in the paper is sound. Every pass flag I checked in 1,415 trials agrees with the 0.1% rule. My concerns are about design, scope and interpretation.

## The abstract, sentence by sentence

| Claim | Verdict | Evidence |
|---|---|---|
| The two NF kinds do not interoperate, and a mixed chain must copy or track ownership | Accurate | §2 |
| XPM lets compatible, rebuilt ONVM NFs share buffers with native NFs on a stock kernel | Accurate | "Compatible", "rebuilt" and "in-process interface" are all stated |
| XPM binds buffers, transfers ownership and reclaims after an ONVM failure | Accurate | §3, §6.6 |
| 4.14 Mpps under overload with the redirect program | Accurate, with a missing condition | Two 5 s trials per size, one session. The loss-limited rates are 3.75–4.00. The shared-interrupt layout, which §6.3.2 shows to be the bottleneck, is not mentioned |
| xdpsock at 4.23–4.29 and four-NF ONVM at 4.6 "in separate tests" | Accurate | Offered loads differ. At a matched 4.5 Mpps the ONVM lead is 5 to 7%, not 10% |
| From 128 to 256 B a backlog makes the driver copy | Accurate for the effect, imprecise for the mechanism | The driver copies all frames up to 256 B, so 64 B frames too. The cost shows from 128 B |
| Copying persists, removes up to 62%, and disabling it restores the rate | Accurate | Saturated rates with the flag off are 3.98–4.01, 3 to 4% below 4.14. Persistence is inferred, as §6.3.1 says |
| "A simple model, fitted after the tests, matches the size of the loss" | Misleading in emphasis | The 62% loss at 256 B is the calibration point, so it matches by construction. Four other cells test the copying term, all from the same system and two days. One earlier XPM trial exceeds the model's 128 B bound by 20% (§6.3.1) |
| Transfer carries 38–39% more 1518 B packets when forwarding, and no more with encryption | Accurate and conservative | One of the two figures uses a copying rate that failed confirmation. The abstract omits that transfer trails by 6% at 64 B on 19 December and ties at 256 B |
| Similar loss-limited rates and 1.9 times the cycles | Cycles accurate, "similar" weakly supported | XPM over the faster adapter ranges from 0.49 to 1.37 across 12 session and size cells. No equivalence margin is given |
| 10–29% slower than frameworks built for that kind, with an earlier reversal | **Misleading** | See cap K3 |
| 20 terminated NFs, every buffer accounted for, median 92.6 ms | Accurate | "Under load" means 0.5 to 1.0 Mpps at 64 B |

I call no sentence false.

## Strengths

1. **The driver finding.** The one-byte change (256 to 257 B) and the flag intervention are a clean causal design with registered outcomes. The paper gives a practical warning: tests at 64 and 1518 B miss the worst case.
2. **Unusual honesty.** Failed registered predictions stay in Table 13, the reversed ONVM campaign is reported, and the authors conclude that XPM "is not a faster way to forward packets".
3. **Cycles per packet is diagnosed correctly.** Multiplying by the packet rate gives 28.0 to 28.3 billion cycles per second for XPM and 14.9 to 15.2 for the fused adapter at all four sizes. The metric counts polling cores, and the paper says so.
4. **The null result on the encryption chain** is measured, localised to a stage and reported in the abstract.
5. **Search logs include failing groups,** which let me check nearly every 25 to 27 December rate.

## Weaknesses, most important first

**W1. The same configuration does not reproduce itself, by more than most claimed effects (§6.2, §6.3.2, §6.4, Tables 2, 4, 8, 9).**
- O2A with the classifier at 1518 B: 3.69 Mpps on the earlier kernel, 2.62–2.90 on the later one, a fall of 21 to 29%.
- One native NF at 64 B: 4.67 (Figure 8), then 3.75 (Table 9), a fall of 20%.
- One ONVM NF at 64 B: 4.21, then 3.234, a fall of 23%.
- The preferred metric moves too. Classifier trials above 5% loss deliver 3.80–3.82 Mpps at 64 and 1024 B on 12–13 December (`ingress-figure.csv`) and 3.06–3.08 on 25 December. The paper recommends saturated rates as the more robust measure but does not report this 19 to 20% shift. If CPU placement also differed between the two campaigns, the paper should say so.
- The control for the split-interrupt test is 2.320 Mpps where four other measurements give 2.81–3.01. In Table 8 the same 128 B load of 3.20 Mpps loses 0.002% in one control and 5.320% in another.

The paper discloses most of these and says the cause is unknown. Disclosure does not make a 2 to 4% gap to xdpsock, a 5 to 8% lead over the adapters or a 10 to 12% gap to FLASH interpretable. The FLASH result is especially exposed: XPM's own earlier one-NF rate, 4.67, is above FLASH's 4.18, and the paper gives the campaign reversal only for ONVM. Kernel, build and date changed together, so an A/B test of the two kernels is the obvious missing experiment.

**W2. Section 4 is not one validated model, and its parts disagree (§4, §6.3, Appendix B).**
- *Equation 3* is a post hoc fit. Nine of 13 checks equal a constant. The four others are two sizes and two programs from the same system, so there is little independent evidence. The model's bound at 128 B is 3.12 Mpps, and an earlier XPM trial delivered 3.74.
- *The functional form is untested.* All tested sizes up to 256 B are multiples of 64, so "one time per cache line" cannot be told from "one time per byte". The driver sizes inline data in 16-byte segments. Sizes such as 100, 160 and 220 B would decide it.
- *The constant is not credible as copying time.* 160 ns per 64 B is 0.4 GB/s, about 500 core cycles per line. The paper admits it has not found the saturated resource, yet the introduction and conclusion call this quantity "copying time".
- *Equation 3 contradicts Equations 1 and 4.* Both interrupts share CPU 23 in this layout, so the framework says demands add. Adding them predicts 1.38 Mpps for the classifier at 256 B, against 1.56 measured. Equation 3 uses a minimum instead because the data need one. The text notes that a shared core "would not give equal rates" but does not reconcile this with the model.
- *Equation 4* loses to a constant on both registered sets. The paper says so, fairly.
- *Equation 2* mainly recovers the imposed delay. Setting the NF demand to zero already predicts the held-out 400 ns point within 6%, against 1.8% for H3.

**W3. The data already hold a better explanation of the slow state, and the paper misses it.** I applied Little's law to the overloaded 192 B trials in `compact-review-points.csv`. Delivered rate times p99 round-trip time is 32,800 to 33,100 packets in all twelve trials, for both programs. One home pool is 32,768 frames. In the copying state the entire pool is therefore queued, most likely for transmission, and reception starves for frames. At 384 and 768 B the same product is 1,300 to 4,900. This matters for three reasons.
- §6.3.2 says the loss is consistent with the kernel being late, "not with XPM running out" of frames. That was shown at 64 and 1024 B and does not appear to hold in the copying range.
- The slow state raises p99 to about 15.5 ms, against 0.3 to 1.2 ms in overload at 384 and 768 B. The paper never reports this.
- It suggests that the large transmit backlog XPM admits sustains the state, so a cap near the driver's low watermark is a testable remedy. The paper offers only a driver flag.

**W4. §5 claims a completeness that §6.1 does not provide.** §5 says "§6.2 and §6.1 report every acquisition". §6.1 does not report the 19 December classifier rates (2.930, 2.417, 2.784 and 2.867 Mpps in `benchmark-update-values.csv`), and Table 3 shows only the faster adapter, which hides the dedicated adapter's 1.821 at 128 B. The omitted 2.417 disagrees by 22% with the 2.953 that Table 4 reports for the same chain, size, program and day. I do not think this is deliberate, but it is the kind of control mismatch the paper should show. Table 13 has a related gap: its redirect constant uses only the 17–18 December rates. With the 19 December rates the constant's error on the first set rises from 9.0% to 14.8%, and the repeat-the-archive error from 7.8% to 16.4%, both worse than the model's 10.8%. The ranking of model and baselines depends on an undisclosed choice of session.

**W5. The headline configuration is one the authors show to be the bottleneck (§6.3.2).** Giving the transmit interrupt its own core raises the 64 B rate by 41 to 52% even against the better controls, yet all other mixed-chain results share one core. "The kernel path sets the rate" is thus partly a statement about interrupt placement. No adapter, copying or redirect-only comparison was repeated with split interrupts, so we do not know whether any ranking survives.

**W6. Comparisons are not matched (§6.4, Table 9, Appendix H).** XPM runs its classifier while FLASH and ONVM run a redirect program. In the mixed chain that choice alone costs 26% of saturated rate, as large as the gaps being measured, and redirect-only XPM was never run on these chains. The search also differs. §5 says final resolution runs from 1% to 5%, but the bracket is 11.9% for xdpsock at 64, 1024 and 1518 B (3.835 passes, 4.290 fails), 11.9% for copying and transfer at 256 B, and 11.1% for stock ONVM at 64 B. The remark that XPM "confirms 3.754–4.001" beside xdpsock's 3.758 reflects that resolution, not a tie.

**W7. The model is never applied to the central question.** Section 4 says a copy adds length-dependent work whose effect depends on the ordering of demands. The paper never estimates the demand of the copying thread or predicts Table 4 from it. Overloaded copying at 1518 B delivers 1.88 to 2.00 Mpps, so the gain is roughly the ratio of the kernel limit to the copy limit. It would be about 1.5 with the classifier and about 2 with the redirect program. The reported 38–39% therefore depends on which XDP program was used and is not a property of ownership transfer.

**W8. Uncertainty is mostly within one session.** Ranges and five-trial medians describe one session at one selected rate. `single-queue-summary.csv` labels its own intervals "within session only". No interval covers sessions, which is the dominant source of variation. Two sessions cannot support "similar" rates without an equivalence margin.

**W9. Generality of the driver finding is thin.** Outside XPM it rests on xdpsock copying in three of six trials with the flag on and none of six with it off (one-sided Fisher p = 0.09). The flag-off result for xdpsock is not in the paper. One NIC, one kernel and one firmware were tested.

## Questions for the authors

1. Does swapping only the kernel build, with XPM and generator binaries fixed, reproduce the 20 to 29% fall? Was the "earlier" build of Table 12 the one that ran on 14–15 December?
2. In the copying state, how many frames are on the port-0 transmit and completion rings? Does a transmit cap below 128 outstanding frames prevent it?
3. Which core or device resource is saturated at 256 B? What is the utilisation of CPU 23 there?
4. Why does Table 4 report 2.953 Mpps for the classifier at 128 B on 19 December when the adapter session of that day confirmed 2.417?
5. Did you compare XPM with FLASH before the kernel update? With 4.67 Mpps then, would XPM have led?
6. Do the adapter and copying results hold with split interrupts?

## Fixes most likely to raise the score

1. **Abstract:** add "over AF_XDP" to the 10–29% range and state that ONVM on its own driver is about twice as fast. Say that the model is calibrated at the 256 B point. This removes the cap.
2. **Kernel A/B in one session,** interleaved, for one native, one ONVM and one mixed chain, with both baselines. This is the most valuable experiment for C4.
3. **Redirect-only XPM on the Table 9 chains,** so the programs match.
4. **A real test of Equation 3:** register predictions for 100, 160 and 220 B, for the classifier, and for xdpsock or an adapter with the copy counters read. Add the pool-occupancy result, and test a transmit cap. This could move C5 to 4.
5. **Predict Table 4 from measured copy demand,** then check it with the redirect program.
6. **Correct "report every acquisition"** or add the missing 19 December rows, and correct the stated 1–5% resolution.
7. **Repeat one headline comparison with split interrupts.**

## Recommendation

Weak reject at 2.5 after the cap, and 2.9 without it. The driver study and the candour deserve a venue. The paper needs matched baselines, a cause for the campaign drift, and a model tested on cases chosen in advance.

```json
{
  "rubric_version": "1.0",
  "paper_commit": "3a27f267",
  "reviewer": "measurement and modelling",
  "wrote_any_part_of_paper": false,
  "confidence": 4,
  "scores": {
    "C1": 2.5,
    "C2": 3,
    "C3": 3.5,
    "C4": 2.5,
    "C5": 3,
    "C6": 3,
    "C7": 3
  },
  "evidence": {
    "C1": "Need argued, not shown (sections 1-2); transfer gives no capacity gain on the motivating scan-encrypt-monitor chain (Table 6), and adapters were not run on it (section 6.2)",
    "C2": "Permanent mbufs plus cross-runtime audit is a new combination over CNDP and the AF_XDP PMD (section 8); persistent mlx5 copying state is a new finding (Table 7)",
    "C3": "Precise ownership protocol (section 3.2, Figure 3); 20 kills with zero unaccounted frames (Table 11, revision-recovery.csv), but only at 0.5-1.0 Mpps and with native crashes outside the fault model (section 6.6)",
    "C4": "Same configurations drift 20-29% between campaigns (sections 6.2, 6.4, Figure 8); classifier versus redirect in Table 9; two 5 s trials per saturated cell; 19 December classifier rates omitted although section 5 says every acquisition is reported",
    "C5": "Copy path confirmed by registered intervention (Table 7); Equation 3 is post hoc with 4 informative checks; Equation 4 loses to a constant (Table 13); Equation 2 passes two held-out points of imposed work (section 6.3.3)",
    "C6": "Honest but dense; one chain appears at many conflicting rates across Tables 2, 4, 8 and 9 and section 6.2, so a non-expert loses the thread",
    "C7": "Failed predictions and reversals reported (Table 13, section 6.4), but the artifact is only planned (section 5) and Tables 5, 6, 8, 14-16 and Figures 7-8 lack trial-level inputs"
  },
  "caps": [
    {
      "id": "K3",
      "evidence": "Abstract: XPM is 10-29% slower than frameworks built for one kind of NF. This holds only for ONVM over AF_XDP. ONVM on its own mlx5 driver is 1.7-2.1 times as fast (section 6.4: 6.891 and 5.512 against 3.234 and 2.911 Mpps), so XPM is 41-53% slower. The abstract omits the condition."
    }
  ],
  "desk_failures": [
    "D5"
  ]
}
```
