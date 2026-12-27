# Second review: XPM, revised version b38c5dde

- **Reviewer role:** systems and networking. **Rubric:** 1.0. **Confidence:** 4 of 5
- **Involvement:** I wrote no part of the paper. I reviewed the previous version (17a10bc5).
- **What I did:** compared the two texts word by word, read the abstract, §1, §6 to §9, and the appendices again, and checked every new or changed number. All 21 data files are identical to the previous set, so the changes are to claims and explanations only.

## 1. Summary

XPM lets rebuilt OpenNetVM (ONVM) secondary processes and in-process native functions share AF_XDP frames across two ports without a user-space copy, and adds an ownership, audit, and restart protocol. The revision corrects the two abstract sentences that triggered my earlier cap, reconciles several conflicting rates, corrects the prior-work date for the DPDK PMD, and withdraws support for its IRQ model. The main scientific problems remain, because no measurement was added: the motivating chain gains nothing, a simpler adapter reaches similar rates with about half the polling cycles, and important comparisons are still unmatched.

## 2. Scores

| Criterion | Previous | Now | Evidence |
|---|---|---|---|
| C1 Problem and significance | 2.5 | 2.5 | §1 and §9 now state that transfer adds no capacity on the scan, encrypt, monitor chain (Table 5: 664.00 vs 660.53 and 16.15 vs 16.15 kpps). Gains still appear only with forwarding NFs. |
| C2 Novelty | 2.5 | 2.5 | §8 now dates custom XDP programs and UMEM sharing in the PMD to DPDK 20.11, which narrows XPM's difference. The permanent mbuf binding with audit and recovery across both runtimes remains new. |
| C3 Design and correctness | 3.5 | 3.5 | §3.2 to §3.4 are unchanged. §6.7 now says that the manager and native NFs share one process and are outside the fault model. Tests remain at 0.5 to 1.0 Mpps, 64 B, without A2O. |
| C4 Evaluation soundness | 2.5 | **3.0** | Every abstract claim, as now worded, is supported by the data. Unmatched comparisons remain in Tables 7 and 8 and are mostly disclosed. |
| C5 Modelling and insight | 3.0 | 3.0 | The driver copy path (Table 10) and the H3 knee (Figure 7) still stand. §6.6 now calls the IRQ predictions weak evidence. |
| C6 Presentation | 3.0 | 3.0 | §6.4 reconciles 2.911 and 3.234 Mpps. The section is still organised by date under three search rules, and §6.6 now gives two sets of model numbers. |
| C7 Reproducibility and integrity | 3.5 | 3.5 | New numbers recompute, including the corrected model. A2O, Figures 6 and 7, and Table 2 still have no trial-level data, and the artifact is still "planned". |

Weighted total 2.9. No cap. **Total 2.9, weak reject.**

**Why C4 changed.** The rubric allows a raise for a changed claim that corrects an overclaim. Two of my reasons for 2.5 were a headline that omitted its direction and an adapter claim that omitted a session that disagreed. Both are now in the abstract. §6.1 and §6.4 also disclose three back-off effects that previously went unexplained. This is a low 3.0. The two undisclosed gaps in W2 below argue against anything higher.

## 3. Caps

**K3 no longer applies.** I decided this again from the new text.

| Reason in the previous review | Now |
|---|---|
| The 3.75-4.00 range held only for ONVM to native | Fixed. The abstract says "two OpenNetVM NFs forwarding to two native ones". |
| "All three sessions" omitted the 20 December replay | Fixed. The abstract says "fixed-rate replays are mixed". This is accurate: the replay favours the adapter (5 of 5 against 3 of 5 at 3.675 Mpps) and the earlier recheck favours XPM (5 of 5 against 0 of 5 at 3.96 Mpps). |
| 3.76 Mpps is the floor of a 3.835 to 4.290 bracket | Not fixed, but not material. I tested it with a measure that does not depend on the search: delivered rate in overload surveys (loss above 1%). XPM is 2.0, 2.2, and 3.6% below xdpsock at 64, 1024, and 1518 B. "Comparable" is a fair word. I did not make this check in my first review. |

I also considered K3 for the 39-53% claim. The upper end depends on a 10% back-off, and §6.1 gives 38% without it. The lower end is honest, the gain is above 30% by any reading of the survey brackets, and the abstract's context is forwarding. I judge this imprecise, not materially misleading.

**K1, K2, K4, K5 do not apply.** No false or hidden result found. The missing mixed chain over the mlx5 PMD is still disclosed (§6.4). No criterion is at 2.0 or lower.

## 4. Status of each earlier finding

| Finding | Status | Detail |
|---|---|---|
| K3.1 Direction and reference in the headline | Partly fixed | Direction is stated. The A2O rate (3.04 Mpps at 1518 B) and the reference's bracket are not in the abstract. |
| K3.2 Replay omitted at 1518 B | Fixed in the abstract | §1 and §9 still say that only the 1518 B order is stable and do not mention the replay. |
| W1 Motivating chain gains nothing | Partly fixed | Now stated in §1 and §9. Not in the abstract. No new workload, and the adapters were not run on it. |
| W2 PMD capabilities dated to 25.11 | Fixed | I confirmed both options and the netdev and queue rule in the DPDK 20.11 guide. |
| W2 Adapter rates against ONVM over the same PMD | Not fixed | See W2 below. |
| W2 Dedicated adapter outlier at 1518 B | Not fixed | 2.862 Mpps in Table 3 against 3.43 and 3.54 in the earlier sessions, with no comment. |
| W3 Classifier XPM against redirect baselines | Not fixed | Still disclosed, still not run. |
| W3 128 B adapter lead inside the copy regime | Not fixed | The driver flag was not changed for the adapters. |
| W4 2.911 and 3.234 Mpps for one configuration | Fixed | §6.4 explains the back-off and gives 1.7x. |
| W4 Kernel-dependent reversal | Partly fixed | §6.4 shows that the baseline may not have changed. The 23% XPM drop still has no cause. |
| W5 Narrow meaning of "native" | Partly fixed | The shared process is stated in §6.7. The abstract and title are unchanged. |
| W6 IRQ model match to a low control | Fixed as a disclosure | §6.6 calls it weak evidence and explains why. The model itself is weaker as a result. |
| W7 Light recovery tests | Not fixed | No new tests. |
| W8 Coexistence | Not fixed | No point below capacity. A sentence about cost on an unbound queue was removed from §7, though §6.3 and Appendix C keep the result. |
| W9 Prior reports of the mlx5 inline path, and why 64 B is spared | Not fixed | No citation, and Table 10 still omits the 64 B runs. |
| D5 Where the artifact will be hosted | Not fixed | |

## 5. Check of new and changed numbers

| New text | From data | Result |
|---|---|---|
| 1.7x at 1024 B (§6.4) | 5.5125 / 3.234 = 1.70 | Correct |
| Baseline backed off from 4.287 after three of five trials lost up to 0.13% | 0.115, 0.034, 0.126, 0.068, 0.126% | Correct |
| XPM 25% slower against that rate | 24.6% | Correct |
| IRQ core 95-99% busy when divided by trial length | 0.950 to 0.994 across the calibration trials | Correct |
| Corrected predictions 2.87 and 4.35 Mpps | 2.87 and 4.35 | Correct |
| Corrected model error 4.6% and 28.1% | 4.6% and 28.1% | Correct |
| 128 B copying: "most of the gain there comes from the search" (§6.1) | See N1 | **Not supported** |

## 6. New findings

**N1. An unsupported statement about 128 B copying (§6.1).** The text says the 128-byte copying rate follows a back-off from 2.940 Mpps, "so most of the gain there comes from the search". At 1518 B, one trial of five failed. At 128 B, **all five** copying trials failed at 2.940 (0.110 to 0.284% loss), while all five transfer trials passed at that same rate. The 11% gain is therefore an upper bound, but the data does not show that most of it is an artifact. The sentence before it, "If one trial of a group fails", makes the two cases look alike. This error is against the authors' interest and is easy to fix.

**N2. A tension over control of the XDP program.** §8 now says the PMD has accepted custom XDP programs since DPDK 20.11. §1 ("Direct NIC-facing control makes it possible to choose") and §6.2 ("Direct manager control also allows XPM to select a classifier") still present that choice as a result of XPM's design. An adapter on a slightly newer PMD has it too. The adapters' DPDK 20.05 limit is a porting matter, and the sentence that explained this was removed from §7.

**N3. The corrected IRQ analysis is not labelled as after the fact, and raises a question about other occupancy figures.** The registered predictions used the wrong denominator. §6.6 replaces them with values computed after the outcomes were known. It should say so. The paper also reports IRQ occupancy of 92.9-95.2%, 99.9% to 74.3%, and 99.6-99.7% elsewhere without saying which denominator each uses.

**N4. The correction implies something important that the paper does not draw out.** If the shared IRQ core is 95-99% busy in every calibration trial, that core is the bottleneck in the layout used for Tables 3 and 4. Those tables then compare kernel work per packet on one saturated core and not the two user-space designs. The paper's own split layout raises classifier XPM at 64 B to 4.26 Mpps, above redirect-only XPM in the shared layout (3.94). The adapters were never run with split interrupts, so the main comparison uses a layout that the paper shows to be limiting. This may also explain the adapter gap in W2.

**N5. §1 and §9 lag behind the abstract.** Both say that four NFs run close to a bare forwarder, without "best of three sessions" or the direction. A2O at 1518 B is 19% below that forwarder.

## 7. Abstract, sentence by sentence

| Sentence | Verdict | Note |
|---|---|---|
| Three background sentences on NFs, ONVM, and AF_XDP, and the need to copy or track ownership | Accurate | |
| XPM runs both kinds in one chain on an unmodified kernel | Accurate, easy to over-read | Existing AF_XDP programs cannot join (§7). |
| Permanent mbuf and home pool, no user-space payload copies | Accurate | |
| Rebuilt from unmodified source; native functions use XPM's interface | Accurate | |
| 3.75-4.00 Mpps for ONVM to native, best of three, comparable to 3.76 | Accurate | 3.76 is a coarse lower bound. Giving 3.84-4.29 would be better. |
| Driver copy path lowers this to 3.08 and 1.41 Mpps | Accurate | |
| 6-8% at 1518 B in all three sessions, replays mixed, order changes elsewhere | Accurate | Now fairly qualified. |
| 39-53% over copying with a slower XDP program | Accurate, imprecise upper end | 38% without the back-off. The abstract does not mention that the chain with real NFs gains nothing. |
| 1.9x cycles, and bypass 2.1x faster | Accurate | The cycle ratio counts polling cores (§6.2). |
| Most forwarding loss is at the NIC receive queue | Accurate | |
| 20 failures, every frame accounted for, 92.6 ms | Accurate, slightly loose | The audit runs at shutdown. |

I call no sentence misleading or false.

## 8. Remaining weaknesses, most important first

**W1. The motivating scenario still shows no benefit (§1, Tables 5 and 6).** The paper now says so openly, which is right, but it leaves the design without a workload that needs it. No chain between plain forwarding and AES at 21.5 kpps was measured, and the adapters were not run on the real chain.

**W2. The adapter comparison is weak (§6.2, Tables 3, 4, 7).** The fused adapter gives similar rates for about half the polling cycles. The comparison runs only in the shared-interrupt layout that the paper shows to be limiting (N4). The paper does not discuss why the adapters run 10-15% below ONVM over the same PMD with four NFs (3.55-3.65 against 4.04 at 64 B, 3.65-3.68 against 4.29 at 1024 B), or why the dedicated adapter falls 16-19% at 1518 B on 25 December.

**W3. Unmatched single-kind comparisons (Table 7).** Classifier XPM is 10-29% slower than redirect-only baselines. The redirect-only XPM program exists, and the run would be short. The largest adapter lead, at 128 B, sits inside the driver copy regime with the flag unchanged.

**W4. Results depend on the session, kernel, and back-off rule (Tables 1, 4, 7, 10).** Redirect-only XPM at 128 B gives 2.19, 2.89, 3.08, and 3.20 Mpps. XPM lost 23% between two patch levels of one kernel with no known cause. The revision has to explain several rates by back-off, which shows that the search rule is not good enough for differences of 5-10%.

**W5. Narrow scope and light fault tests (§3.6, §6.7, §7).** Native NFs must be written for XPM and share the manager's process, so a native NF crash stops both runtimes. Recovery was tested at no more than about a third of capacity, with 64 B frames, and not in the A2O direction.

**W6. Little is left of the model (§4, §6.6).** By the paper's own correction, an IRQ demand is close to the inverse of the archived rate. The H3 knee mainly recovers the imposed work. The driver copy-path result is the strongest insight, and it lies outside the model.

## 9. Desk checks

| Check | Result |
|---|---|
| D1 | Pass. Technical content ends on page 20, references on page 22, appendix on page 25. |
| D2 | Pass on the PDF text. Build hashes remain a risk if the repository is public. |
| D3 | Pass (§5). |
| D4 | Pass. The new reference [26] exists and supports its sentence. |
| D5 | **Incomplete.** No hosting location for the artifact. |
| D6, D7 | Cannot be judged from the PDF. |

## 10. Fixes most likely to raise the score

1. Run copying, transfer, and both adapters while sweeping NF cost from forwarding to AES. This helps C1, C4, and C5 together.
2. Repeat the adapter comparison with split interrupts.
3. Run redirect-only XPM in Table 7, and the driver flag for the adapters at 128 B.
4. Text only: correct the 128 B copying sentence (N1), label the corrected IRQ numbers as after the fact (N3), align §1, §6.2, §8, and §9 (N2, N5), comment on the dedicated adapter's 2.862, and name the artifact host.

## 11. Recommendation

Weak reject, closer to borderline than before. The abstract is now fair, and I would defend the paper's honesty in discussion. I could not yet defend its need: the evidence still does not show a chain for which this design is the right choice over a simpler adapter.
