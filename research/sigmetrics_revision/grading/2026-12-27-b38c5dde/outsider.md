# Review of the revised version: XPM: Zero-Copy Interoperability for Heterogeneous Network Function Chains

- Rubric version 1.0, paper commit b38c5dde (earlier review: 17a10bc5)
- Role: SIGMETRICS reader from storage and distributed-systems performance evaluation. I know AF_XDP, DPDK and OpenNetVM by name only.
- I wrote no part of this paper. I read my own earlier review and no other.
- Basis: the PDF only, all 25 pages. I did not open the data. The revision reports no new measurements.
- Confidence: 3

## 1. Summary

XPM is a user-space manager that lets OpenNetVM functions and functions written to XPM's own in-process AF_XDP interface work on the same packet buffers without copying. The revision keeps the design and all measurements, and it adds disclosure: the null result on the realistic chain, mixed replays, back-off effects, and a flaw in the interrupt model. The evidence for choosing XPM over the leaner adapter has not changed, and one abstract edit removed the words that limited the copying result to forwarding.

## 2. Scores

| Criterion | Before | Now | Evidence in the revised text |
|---|---|---|---|
| C1 Problem | 2.5 | 2.5 | The motivating chain (§1) still gains nothing from transfer (§6.3, Table 5: 16.15 kpps both at 1518 B). §1 and §9 now say so. The need is still argued, not shown (§2) |
| C2 Novelty | 2.5 | 2.5 | The adapter runs the same four stages at similar rates (§6.2). §8 now says the stock driver has had custom XDP programs and a cross-port shared UMEM since DPDK 20.11. What remains is two kept interfaces plus audit and reclamation |
| C3 Design | 3.5 | 3.5 | Precise owners, invariants and guard (§3.2 to §3.4), 20 hardware kills (§6.7). §6.7 now states that a native NF shares the manager's process and is outside the fault model |
| C4 Evaluation | 2.5 | 2.5 | More confounds are admitted, none is removed. Search effort is unequal (§6.2), Table 7 has unmatched XDP programs, and the XPM drop of 23% has no known cause (§6.4) |
| C5 Modelling | 3.0 | 3.0 | Table 10 is a causal finding with six registered outcomes, and the knee model holds at 1024 B. §6.6 now calls the IRQ predictions "weak evidence" |
| C6 Presentation | 2.5 | 2.5 | The null result is easier to find. §6 is still organised by date and search rule, and the new paragraphs in §6.4 and §6.6 are hard for a non-expert |
| C7 Reproducibility | 3.0 | 3.0 | Disclosure is better and was already good. The artifact is still "planned" (§5) |

Weighted total: 2.70. Cap: **K3**. Total: **2.5, weak reject**. The verdict band is the same as before (2.7, weak reject).

**Why no criterion moved.** The rubric asks for new evidence or a changed claim for a move of 0.5. There is no new evidence. The changed claims correct the text around the results, and the results that set my scores are the same. I looked hardest at three:

- *C4 up?* The abstract now admits that the replays are mixed. That corrects an incomplete claim. The unequal search, the unmatched programs and the unexplained drop still place it between anchors 2 and 3.
- *C2 down?* The new sentence in §8 removes one advantage that §1 claims. Reclaiming frames held privately by a dead process is still something no compared system is shown to do.
- *C5 down?* The IRQ model is now shown to be nearly circular. Anchor 3 is still met by Table 10 and the knee experiment.

## 3. Caps

- **K3 applies.** Claim: "With a slower XDP program, ownership transfer delivers 39–53% more 1518-byte packets than copying." Missing condition: **the NFs only forward packets and do no other work.**
  - The paper's own application chain shows a gain of zero at the same frame size (§6.3, Table 5).
  - The authors treat the condition as necessary. §9 now says transfer "adds no capacity when encryption is the bottleneck", and §1 says the same. The abstract does not.
  - The earlier abstract opened the paragraph with "With four forwarding NFs". The new opening is "With two OpenNetVM NFs forwarding to two native ones". I read that as the order of the chain, not as what the NFs do. The only other scope word is in a later sentence about loss.
  - The abstract starts with firewalls and traffic monitors, so a reader will apply the 39–53% to them.
  - In my earlier review I considered this cap and did not apply it, because the paragraph stated the scope. That reason is gone. This is still a close call, and one clause would remove the cap.
- **K1, K2: no.** I found no false headline claim, and nothing is hidden.
- **K3 on the adapter sentence: no.** "Fixed-rate replays are mixed" supplies the missing condition.
- **K4: no.** §6.4 still says that a mixed chain over the bypass driver was not built and could win.
- **K5: no.** No criterion is at 2.0 or lower.

## 4. Status of each earlier finding

| # | Earlier finding | Status | Where |
|---|---|---|---|
| 1 | The motivating chain shows no benefit, and only §6.3 says so | Partly fixed | §1 and §9 say it now. The abstract does not. The adapters were still not run on it |
| 2 | TCP sharing is not tested below XPM's limit | Not fixed | §6.3, Table 14. §7 also lost its sentence about the cost to TCP |
| 3 | No measured reason to choose XPM over the fused adapter | Not fixed | No comparison at equal cores, of latency, or of recovery |
| 4 | Throughput differences are near the method's resolution | Partly fixed | More back-offs disclosed (§6.1, §6.4). Still no intervals, and search effort is still unequal |
| 5 | The environment is not under control | Partly fixed | §6.4 adds that XPM used the classifier in both campaigns and that the baseline may not have changed. The cause is still unknown |
| 6 | Table 7 uses unmatched XDP programs | Not fixed | "We have not run the redirect-only XPM here" |
| 7 | The model does not explain the ceiling near 4 Mpps | Partly fixed | The weakness is admitted. The explanation is still missing |
| 8 | "Cycles per packet" counts polling cores | Not fixed | Abstract, §1 and §9 are unchanged. Only §6.2 says it |
| 9 | One host, one NIC family, one queue | Not fixed | Disclosed in §7 |
| 10 | Wrong inference about the bypass gap | Fixed | §6.4 now splits the gap between the XDP path and XPM |
| 11 | 2.911 vs 3.234 Mpps for one configuration | Fixed | §6.4 explains the back-off and gives 1.7× |
| 12 | The 128 B copying gain is a search effect on 25 December | Fixed | §6.1 |
| 13 | Abstract omits the replay that favours the adapter | Fixed | "Fixed-rate replays are mixed". §1 and §9 do not mention it |
| 14 | Abstract omits the forwarding-only scope of 39–53% | Not fixed, and worse | See K3 |
| 15 | "One 64-byte NF", "adapter", "fused", "mbuf", "slower XDP program" unclear in the abstract | Not fixed | |
| 16 | The 3.76 Mpps reference is a lower bound | Not fixed in the abstract | §6.4 gives the limit as 3.835 to 4.290 |
| 17 | Table 9 rows do not name the XDP program | Not fixed | Controls of 0.002% and 5.320% at one load |
| 18 | Figure 6: program not named, dip at three NFs unexplained, no visible bars | Not fixed | |
| 19 | Figure 3 has no drop edge from NATIVE or DPDK to FREE | Not fixed | Step (4) of §3.2 describes it |
| 20 | Newer AF_XDP PMD at 1.03 Mpps vs repaired older PMD at 3.86 | Not fixed | Tables 7 and 8 |
| 21 | Why does the copy path (frames up to 256 B) spare 64 B frames? | Not fixed | §6.6 |
| 22 | Dates, "acquisition", "campaign", "cohort" as labels | Not fixed | §6 |
| 23 | No single message | Not fixed | |
| 24 | Desk risks: appendix pages, build hashes, artifact location | Not fixed | See section 9 |

## 5. New errors and contradictions

1. **The classifier explanation conflicts with the next paragraph (§6.4).** The text says the classifier "may explain part of the gap" to OpenNetVM. It then says XPM used the classifier in both campaigns, and in the earlier one XPM led by 3 to 6%. So the classifier alone cannot explain the gap. Something about the classifier on the newer kernel might. The same question reaches §6.1, where the classifier "limits this chain to about 3 Mpps": one NF with that classifier reached 4.21 Mpps on the older kernel.
2. **§6.6 and Appendix B disagree on the IRQ model.** §6.6 says repeating the archived rate "beats the model (Appendix B)". Appendix B now gives a corrected model error of 4.6% on that set, below the 7.8% for repeating the archive. It also gives 28.1% on the second set, which equals the constant predictor, while §6.6 reports only 29.2%. The correction is after the fact, so it should not become the headline, but the two passages must agree.
3. **The paper keeps results from a normalisation that it says is wrong.** §6.6 shows that the interrupt demands were divided by the wrong time base. The utilisation threshold (0.880), the first pair of predictions and Table 13 still use it. §4 defines the demand without mentioning the problem. With the corrected base, the shared-layout prediction is 24% above that session's confirmed rate (2.87 vs 2.32).
4. **§1 and §6.2 claim an advantage that §8 now gives away.** They present the choice of XDP program as a result of XPM's direct control. §8 says the stock driver has accepted custom programs since at least DPDK 20.11. The adapter lacks this only because it is built on 20.05. The sentence in §7 on what a newer DPDK would require was deleted, so the reader meets the question without the answer.
5. **"Spanning both runtimes" is too broad for recovery (§8).** §6.7 now says that a failed native NF is outside the fault model because it shares the manager's process. The audit spans both runtimes, and recovery covers one. The Figure 1 caption ("restarts failed NFs") has the same problem.
6. **"We keep only the cache result of that campaign" (§6.4).** The result kept from a withdrawn comparison is the one that favours XPM. The words "with the same number of polling cores" were removed, so its fairness is now less clear. §6.5 and Figure 6 also use data from that older kernel. Please say whether they belong to the same campaign.

## 6. New unclear text

- §6.4: "The baseline may not have changed. Its 3.858 Mpps, against 4.00 before, follows a 10% back-off from 4.287 Mpps, where three of five trials lost up to 0.13%." I needed three readings. It means that the baseline probably did not slow down, so XPM's loss is larger than Table 7 shows. Say that first.
- §6.4 adjusts the baseline for its back-off but does not say whether XPM's own 3.234 Mpps also followed one.
- §6.6: "The demands divide IRQ ticks by all CPU ticks in a snapshot, and those totals exceed the trial length." A reader outside the area will not see that the consequence is a nearly circular prediction. The text should say so in plain words.
- Abstract: the headline now names the chain direction, which is good. It does not say that the other direction is slower (3.04 vs 3.69 Mpps at 1518 B, 18% lower, §6.3).
- The lesson "measure per-packet demand near saturation" was deleted from §8. It was one of the most useful sentences for readers outside networking, and §9 does not carry it.

## 7. The abstract, sentence by sentence

| # | Sentence (short) | Clear? | Supported by the body? |
|---|---|---|---|
| 1 | NFs are often chained on one host | Yes | Asserted, no citation |
| 2 | Some are written for OpenNetVM | Yes | Yes, §2 |
| 3 | Others use AF_XDP | Yes | Yes, §2 |
| 4 | Mixing needs copying or ownership tracking | Yes | Yes, §2 and §3 |
| 5 | XPM runs both kinds in one chain | Broader than it is | Partly. Standalone AF_XDP applications are excluded (§7) |
| 6 | Permanent mbuf and home pool | "mbuf" undefined | Yes, §3.1 |
| 7 | Compatible functions, unmodified source | "Compatible" is vague | Yes, for four named functions (§3.2) |
| 8 | 3.75–4.00 Mpps, comparable to a forwarder at 3.76 | "Forwarding to two native ones" is ambiguous | Yes, Tables 3, 4 and 8. Best of three sessions against a lower bound |
| 9 | A driver copy path lowers this at 128 and 256 B | Yes | Yes, Table 10. The controlled 128 B value is 2.89 |
| 10 | 6–8% above the faster adapter, replays mixed | Better. "Adapter" undefined | Yes, §6.2, Table 4 and Appendix A |
| 11 | Transfer delivers 39–53% more than copying | "Slower XDP program" undefined | Numbers yes (Table 1). **Misleading without the condition that the NFs only forward** (§6.3). Against the rate just above the back-off, the second session gives 38%, not 53% (§6.1) |
| 12 | 1.9× cycles, bypass 2.1× faster with one 64-byte NF | Hard to parse | Numbers yes. **Cause is loose**: the 1.9× mainly counts polling cores (§6.2), and the 2.1× uses XPM's slower program |
| 13 | Most loss is at the NIC receive queue | Yes | Yes, §6.6 and Figure 8 |
| 14 | Every frame accounted for after 20 failures | Yes | Yes, Table 11, at 0.5 to 1.0 Mpps |

No sentence is false. Sentence 11 is the one I call misleading.

## 8. Remaining weaknesses, most important first

1. **No measured reason to choose XPM over the fused adapter (§6.2, Tables 3 and 4).** Similar rates, about half the CPU for the adapter, and no comparison of latency, recovery or equal cores. §8 now removes the choice of XDP program as a difference.
2. **The benefit appears only when NFs do nothing (§6.3, Table 5).** The realistic chain gains nothing, the adapters were not run on it, and no experiment shows how much NF work makes the gain vanish. The abstract does not say this.
3. **Differences are close to the resolution of the method (§5, §6.1, §6.2, Tables 1, 4 and 7).** The revision explains several differences as single 10% steps. That confirms the problem. It needs equal search effort and intervals.
4. **An unexplained 23% drop, with a confounded comparison on top (§6.4, Table 7).** The new text suggests that only XPM slowed down. Running the redirect-only program in Table 7 would separate the causes.
5. **The capacity model does not explain the ceiling (§6.6, Table 13).** Equation 1 misses in both directions, and Equation 3 is nearly circular and does not predict new sizes.

## 9. Desk checks

| Check | Result |
|---|---|
| D1 | Needs checking. The body ends on page 20, and pages 23 to 25 are technical appendices |
| D2 | No names seen. Build hashes 99941851 and 43ab24b are still printed (§6.7) |
| D3 | Pass (§5) |
| D4 | Not verified. One new reference, [26]. I did not use the web |
| D5 | Partial. No location is given for the artifact |
| D6, D7 | Cannot be judged from the PDF |

## 10. Strengths

1. The ownership and reclamation design is clear and careful.
2. The driver copy-path study (Table 10) is excellent and useful beyond this system.
3. The authors correct their own results in public: a flawed normalisation, a baseline that may have been faster than reported, and a null result in the introduction and conclusion. Few papers do this.

## 11. Fixes most likely to raise the score

1. **Abstract, sentence 11.** For example: "When NFs only forward, ownership transfer delivers 39–53% more 1518-byte packets than copying, but it adds nothing when encryption limits the chain." This removes the cap.
2. **Run XPM and both adapters on the realistic chain and on one lighter NF.** Plot gain against NF cost.
3. **Compare recovery, latency and equal-core throughput with the adapter.**
4. **Run redirect-only XPM in Table 7.**
5. **Use one search rule for all systems and report intervals.**
6. **Make §4, §6.6, Table 13 and Appendix B use one definition of interrupt demand**, or move the IRQ model to the appendix.
7. **Organise §6 by question** and list program, kernel and search rule per experiment in one table.
