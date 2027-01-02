# Review: XPM, Zero-Copy Interoperability for Heterogeneous Network Function Chains

- Role: measurement and modelling reviewer. Rubric 1.0. Paper commit ed3032be.
- I wrote no part of the paper. I did not read any earlier or parallel review.
- I read all 37 pages and recomputed from `data/`. Confidence: 4.

## Summary

XPM puts DPDK mbufs and AF_XDP descriptors over one UMEM, so that OpenNetVM NFs and in-process native NFs can hand packets to each other by transferring ownership.
The measurement study finds that (a) a copy path in the mlx5 driver cuts 128 to 256 B rates by up to 61% and can persist, (b) ownership transfer doubles a copying crossing at 1518 B until an NF costs about as much as the copy, and (c) XPM and adapters inside OpenNetVM reach similar rates while XPM uses up to twice the cycles.
The reporting is unusually candid and the numbers reproduce, but the analytical model explains little of what varies most, and several abstract percentages are steps of the rate search rather than measured differences.

## Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem | 3.0 | §1 and §2 argue the need and do not show it. In the motivating scan, route, monitor chain XPM beats the adapters by 12% with a 64-byte scan and by 1% with a full scan (3.026 against 2.698, 1.488 against 1.470 Mpps). §6.4 concedes that a mixed chain over the mlx5 PMD "could outperform every mixed chain measured here". |
| C2 Novelty | 3.0 | Permanent pinned mbufs plus cross-runtime ownership and recovery is a capability that no compared system has. The parts are known: CNDP headers and home pools, the DPDK AF_XDP PMD, and the mlx5 rate drop with its workaround [15, 23] (§6.3.1, §8). |
| C3 Design | 3.5 | Precise states and two invariants (§3.2, Figure 3). 40 of 40 supervised kills in the data recover with balanced audits. Kills are at 0.5 to 1.0 Mpps and 64 B only, conservation is audited only at shutdown, a native crash stops everything, and a copying-mode stall is undiagnosed (Appendix H). |
| C4 Evaluation | 3.0 | Saturated leads of 7 to 9% repeat in every best-layout session, and the doubling is robust. Abstract loss-limited percentages are search-grid ratios (§6.1, Table 2). Adapters keep 2 to 4 idle cores and one interrupt core. One host, one NIC family. Mostly disclosed. |
| C5 Modelling | 3.5 | The copy path is confirmed by intervention (Table 5) and appears in xdpsock and the fused adapter. Equations 1 and 2 are a textbook bound with one measured rate per mode. The interrupt model loses to a constant (Table 10), and the adapters miss Equation 2 by up to 36%. |
| C6 Presentation | 3.0 | An expert can follow it. Three kernel builds, two XDP programs, two layouts, two rate definitions and about 20 numbers in the abstract lose a non-expert. Key caveats sit in Appendices H, L, Q and S. |
| C7 Reproducibility | 3.5 | Table 13 lists failed registrations and Appendix E the exclusions. Every number I recomputed matches. The artifact is still "planned" with no host named (§5), and some contrary data are not reported (weakness 4). |

Total by `score.py`: **3.2, borderline**. No cap applies.

## Caps

None applied.

- **K2:** no abstract claim is false in the configuration it came from.
- **K3, considered and not applied:** three abstract clauses are misleading or omit a condition (see the table below), but all three understate XPM. The abstract also does not say that the adapters had one interrupt core and idle cores. That could favour XPM, but its effect is unmeasured and §6.1 discloses it.
- **K4:** the strongest missing baseline, a mixed chain over the mlx5 PMD, is named as missing in §6.4. The adapters' missing second interrupt core is named in §6.1.
- **K5:** no criterion is at 2.0 or lower.

## Desk checks

| Check | Result |
|---|---|
| D1 | Pass. Technical content ends on page 20. The call says reviewers need not read appendices, and several main claims need them. |
| D2 | Pass for the PDF. |
| D3 | Pass (§5). |
| D4 | Pass on a spot check of five: RFC 9971, FLASH, the 2023 driver study, commit c2273219, Palladium. |
| D5 | **Fail in the PDF.** "Planned artifact package", with no location. |
| D6, D7 | Not checkable from the PDF. |

## Abstract, sentence by sentence

| Claim | Verdict | Evidence |
|---|---|---|
| Unmodified-source ONVM NFs share buffers with native NFs on a stock kernel | Accurate | §3.6. The ONVM library is modified, and the contract is single-segment, single-reference. |
| The driver copies small frames, up to 61% of saturated rate at 128 to 256 B | Accurate | Recomputed 1.560 against 4.00 Mpps with copying disabled at 256 B. Build 149, shared layout. |
| At 192 and 256 B the slow state lasts until a whole pool has drained | Accurate for the layout tested | 11 of 12 trials hold 32,329 to 32,759 packets. It drains only if load falls below the slow rate. Not tested in the best layout (weakness 4). |
| Transfer doubles copying with forwarding NFs | Accurate | 4.042 against 2.021. My search brackets give 1.9 to 2.1 times. |
| Adds two thirds when a scanner reads the start | Accurate, one session | 3.026 against 1.814, +66.8%. |
| Adds nothing when it reads all of it | **Misleading in part** | The −2% follows an undisclosed 10% back-off. The data allow about −7% to +9% at the loss limit. Saturated, transfer leads by 12 to 25%, and by 41% in the best layout. |
| 5% less at 512 B | **Misleading** | The sign is not established (weakness 1). |
| About the same at 1024 B, 5 to 8% more at 1518 B | Accurate as confirmed rates | −2.7% and +5.3%, then +5.3 to +8.1%. The magnitude is a grid step. |
| 10% behind with a program that inspects | **Misleading in magnitude, condition omitted** | One session. 4.422 × 0.9 = 3.980: the gap equals the back-off constant. Only XPM ran the inspecting program. Saturated, XPM leads by 2 to 4%. |
| Up to twice the cycles, every core | Accurate | Up to 1.99 times. It counts cores: 29.7, 23.1 and 16.5 Gcycle/s for 9, 7 and 5 cores. |
| Leads ONVM over AF_XDP by 6 to 15% and FLASH by 7 to 25% | Accurate, with conditions | Two sessions, one boot, 64 and 1024 B only, one layout per system. Four of eight ONVM cells are a single 6% grid step. |
| Orders can change. ONVM on the DPDK driver was about twice as fast | Accurate for the slower program on build 149 | Against the fastest XPM rates in Table 6 (another build) the ratio is 1.43 at 64 B and 1.03 at 1024 B. |
| XPM recovers every buffer. A stock adapter resumes only with a watchdog | Accurate for SIGKILL only | After SIGTERM the stock adapter resumed in 5 of 5 trials without a watchdog (§6.1). |

## Is the model a real contribution?

**Only in part.**

- **Equations 1 and 2** are the utilization law with an effective capacity measured per mode and per operating regime. Copying needs X0 = 2.021 at the loss limit and 1.636 in overload. Nothing predicts either value from the copy's cost: memcpy takes 271 ns, while the stage takes 495 to 611 ns.
- **Past the knee, the imposed work dominates.** I compared a null model with zero NF demand. Mean error in overload is 3.2% against 1.8% for transfer, and 3.9% against 2.7% for copying. The fitted 33 ns helps, but the test is easy. The authors say so in Appendix M.
- **It fails for two of the three designs.** With the same 33 ns, both adapters miss by 35 to 36% at 200 ns in overload, with a mean of 21%, and by up to 20% at the loss limit. They need about 187 ns instead of 33. Section 6.2 quotes only the two modes that fit. Appendix S gives the excess in nanoseconds and calls it unexplained.
- **Equation 3** fits 13 cells within 3.7%, post hoc, and only 4 of them test the copying term. The registered test at six new sizes is within 1.0%, but reusing the rate of an earlier size with the same segment count gives 1.4%. Its two times per descriptor have no explanation, and it does not say when copying is entered.
- **The interrupt model** loses to a constant: 10.8% against 9.0%, and 29.2% against 28.1%.
- **The largest effects are outside the model:** kernel build (35% for the classifier) and core layout (14% for XPM, 11 to 16% for the adapters).

**What does count:** the driver finding. A registered flag intervention, a one-byte size change, a pool-sized backlog, and the same behaviour in the fused adapter and partly in xdpsock make a causal finding of use to any AF_XDP user on this NIC.

## Strengths

1. Interventions, not correlations, support the driver copy path (Table 5, Figure 6).
2. Outcomes were registered before trials, and the failures are listed (Table 13).
3. Two rates are reported. The saturated rate gives a stable ranking where the loss-limited rate does not.
4. The authors searched layouts for the baselines after finding that their own lead came from placement (§6.1).
5. Conclusions against their own system are stated plainly: cycles, kernel bypass, recovery not unique.

## Weaknesses, most important first

**1. The abstract's loss-limited percentages are search arithmetic (§6.1, Table 2, Appendix R).**
Confirmed rates from 512 to 1518 B in the best layouts take only six values: 3.875, 3.980, 4.190, 4.306, 4.422 and 4.655 Mpps.
- At 512 B, XPM failed at 4.422, stepped back 10% to 3.980, and was never confirmed at the adapters' 4.190. Yet all six XPM surveys at 4.51 Mpps pass, while all twelve adapter surveys there fail, and XPM saturates 8 to 9% higher. The sign of "5% less" is not established.
- The paper ranks systems when the order repeats in every session, or when one passes where the other always fails. At 512 B these two rules point in opposite directions.
- Repetition is weak evidence here, because each session visits the same grid.
- The "10% behind" with the classifier is exactly the back-off factor.
- The authors cite RFC 9971, which addresses this problem, and did not use it. No interval is given for any ratio.

**2. The adapter baseline is constrained where it matters (§6.1, Appendix K).**
XPM uses all nine cores. The dedicated adapter uses seven and the fused one five, and neither was given a second interrupt core. The paper's own split-interrupt test raises XPM's rate by 41% or more at 64 B, 21% at 1024 B and 4% at 128 B. "CPU time more than speed" therefore depends on an experiment not run. FLASH and ONVM in Table 6 had no layout search, although §6.1 shows that layout can flip an order. The inspecting program was run only in XPM.

**3. The model is thin and its failures are under-reported (§4, §6.2, Table 10, Appendix S).**
See the section above. The adapter misfit of up to 36% belongs beside the "within 3.5%" for transfer.

**4. Data that contradict or complicate claims are not reported.**
- `december30-packing-counts.csv`: in XPM's best layout at 6.0 Mpps, 224 B delivers 2.51, 3.28 and 3.84 Mpps and 240 B delivers 2.30, 2.97 and 3.27. Equation 3 gives 2.17 and 1.98. Only 22 to 79% of frames are copied. So copying does not reliably take hold there, even in sustained overload. The paper mentions only the four new sizes from that day.
- Full scan: transfer failed 4 of 5 trials at 2.205 Mpps and stepped back 10%, although both 5 s surveys pass at 2.25. §5 promises to say where this matters. Neither §6.2 nor Appendix S does.
- The same cell shows a p99 RTT of 3.8 ms for copying and 0.14 ms for transfer at nearly equal rates. This favours XPM and is also missing.
- "p99 within 2% at every size" holds for the redirect program with forwarding NFs. With real NFs at a common 1.0 Mpps, XPM is 5.6% and 6.8% above the fused adapter. With the classifier it is 8 to 11% above.

**5. "The kernel's receive path sets the rate" is overclaimed (§1, §6.3.2, §9).**
- The program swap that supports it gains 35% on build 149 and only 2% on build 163.
- The xdpsock reference (4.23 to 4.29 Mpps saturated) is below XPM's best layout (4.9) and below XPM's one-NF chain, which confirms 5.36 Mpps.
- The same kernel and program give 4.25 to 4.92 Mpps depending on which worker moves.
- The counter ratio falls to 0.17 in later trials.
- The conclusion drops the "consistent with" of §6.3.2.

**6. Replication is narrower than it looks.** The single-runtime leads come from one boot, and the paper shows that builds move the classifier by about 35%. XPM's own rate moves by 9 to 32% between sessions, more than the leads claimed. The scanner comparison with copying, the best-layout classifier result and the bypass reference are single sessions.

**7. The copying baseline is the authors' own and has an undiagnosed defect.** One thread does the whole crossing. It delivers less as load rises, and nearly zero at 6.0 Mpps in the best layout (Appendix H). The 460 ns rule is a property of this implementation. The "saturated rate" of §5 is also not well defined for a system whose rate falls with load.

**8. Density.** The abstract asks the reader to hold about 20 numbers under four changing conditions.

## Controls checked against the same configuration elsewhere

| Configuration | Rates (Mpps) | Explained? |
|---|---|---|
| O2A classifier, 1518 B | 3.69 (138), 2.36 to 2.90 (149), 3.98 best layout (163) | Tied to build, cause open |
| O2A classifier, 128 B, 19 December | 2.417 and 2.953 on the same day | No, disclosed in Appendix Q |
| O2A classifier, 64 B, 19 December | 2.320 as split-interrupt control, 2.805 and 2.930 otherwise | Disclosed in Appendix K |
| O2A redirect, 64 B, shared layout, build 163 | 4.042 then 3.561 a day later | Back-off |
| O2A redirect, 64 B, best layout | 4.652, 3.769, 3.674 | Back-off. Third session not in Table 2 |

## Numbers recomputed

| Quantity | Paper | Mine |
|---|---|---|
| Transfer against copying, 1518 B | 4.042 / 2.021 | 4.042 / 2.021 |
| 64-byte scan | 3.026 / 1.814 | 3.026 / 1.814 |
| Full scan | 1.488 / 1.516 | 1.488 / 1.516 |
| Best-layout saturated lead | 7 to 9% | 6.6 to 9.0% |
| Table 6 leads | +6.2 to +14.8, +6.8 to +25.0% | Same |
| Copy-path loss at 256 B | 61% | 61% |
| Equation 3, 13 cells | Within 3.7% | 3.66% |
| Equation 2, transfer and copying | 3.5%, 7.7% | 3.5%, 7.7% |
| Interrupt model and constant | 10.8 / 9.0, 29.2 / 28.1% | Same |
| Crash gaps, XPM and stock adapter | 85 ms, 2.2 s | 84.6 ms, 2.17 s |
| Excluded trials | 3, 19, 17 | 3, 19, 17 |

## Questions for the authors

1. What does XPM confirm at 4.19 and 4.31 Mpps at 512 B, in 30 s trials?
2. What do the adapters reach with a second interrupt core inside the same nine-core budget?
3. Why do the adapters need about 187 ns per packet where XPM needs about 21 ns? Is it the standing queue that you suspected?
4. Why does 224 to 240 B copying not persist in the best layout at 6.0 Mpps? Do 192 and 256 B behave the same way?
5. If the kernel path is the limit, why does the one-NF chain reach 5.36 Mpps?
6. Were the build 163 mixed-chain sessions separated by a reboot?

## Fixes most likely to raise the score

1. Replace point ratios with brackets or intervals. Run both systems at the same fixed rates, in random order, across several reboots. Report the loss curve near 0.1%. (C4)
2. Give the adapters a second interrupt core, and run the inspecting program in them. (C4)
3. Report the adapter misfit and the 30 December 224 and 240 B trials in the main text. Repeat the slow-state test in the best layout. (C5, C7)
4. Predict the copying rate and the layout effect from independently measured costs, or present Section 4 as a diagnostic. (C5)
5. Soften the kernel-path claim, or test it on build 163. (C4)
6. Cut the abstract to three findings with one number each, and host the artifact. (C6, C7)
