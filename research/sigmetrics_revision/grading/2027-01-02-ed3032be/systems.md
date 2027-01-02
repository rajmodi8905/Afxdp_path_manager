# Review: XPM: Zero-Copy Interoperability for Heterogeneous Network Function Chains

- Role: systems and networking (NFV, DPDK, AF_XDP, eBPF/XDP, NIC drivers)
- Paper commit: ed3032be. Rubric version 1.0.
- Involvement: I wrote no part of this paper, and I read no earlier review or score.
- Confidence: 4 of 5
- Material: the whole PDF with appendices, the rendered figures, and the files in `data/`.

## 1. Summary

XPM is a user-space manager that owns two AF_XDP sockets over one UMEM and gives each frame a permanent DPDK mbuf, so rebuilt OpenNetVM (ONVM) processes and in-process callbacks can work on the same frame without a payload copy. The paper measures a four-stage mixed chain on one host and one NIC family, and compares it with copying, with two adapters that run the same callbacks inside ONVM, and with single-runtime systems. The main findings are a slow state caused by the mlx5 driver's transmit inlining, a rule for when avoiding a copy helps, and the result that the second runtime costs cores but gives roughly the same rate as the simpler adapter.

## 2. Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem and significance | 3.0 | The abstract says operators "may want" this, and no deployment or user is shown. Both designs need the AF_XDP code ported (§1). With real NFs at the loss limit XPM leads the better adapter by 1–15% in the shared layout (§6.2). In the best layouts it leads by 1–10% in overload (Table 17), and by 19% in the one loss-limited cell, partly through the search (Appendix H). |
| C2 Novelty | 3.0 | Shared UMEM, fixed headers, and home-pool return exist in CNDP (§8). External-buffer mbufs and the zero-copy PMD exist in DPDK. The new parts are the cross-runtime owner tags and audit (§3.2, §3.4), and the persistence of the known mlx5 copy path (§6.3.1). |
| C3 Design and correctness | 3.5 | Clear states, invariants, and guard (§3.2), 40 XPM kill trials with balanced audits (§6.1, §6.6), and a 5,000-attempt fixture. Kills ran only at 0.5–1.0 Mpps, a native crash stops everything, and a stall in the copying mode is unexplained (Appendix H). |
| C4 Evaluation soundness | 3.0 | Interleaved, repeated, and registered trials with a layout search (Tables 2, 3, 6). The adapters got no second interrupt core (§6.1), no mixed chain ran on the mlx5 PMD (§6.4), and a kernel build changes rates by about 45% for an unknown reason. Most of this is disclosed. |
| C5 Modelling and insight | 3.5 | The flag and the one-byte change confirm the driver cause (Table 5), which also affects `xdpsock` and the adapter. Equation 2 fits transfer within 3.5%, and copying misses by up to 7.7% (§6.2). The IRQ model does not beat a constant (Appendix B), and Equation 3 is untested at new packing counts (§6.3.1). |
| C6 Presentation | 3.0 | The sentences are clear, but results are spread over three kernel builds, two XDP programs, two layouts, and 20 appendices. The "Core layout" paragraph of §6.1 is very hard to follow. |
| C7 Reproducibility and integrity | 4.0 | All the headline rates that I recomputed match. Failed predictions are listed (Table 13) and exclusions are counted (Appendix E). The artifact is only "planned" in the PDF, and one latency result in the data is not reported (weakness 5). |

Weighted total: 3.175, rounded to **3.2, borderline**. No cap applies.

## 3. Caps considered

- **K2:** not applied. I found no false headline claim in the abstract.
- **K3:** considered for the adapter comparison, and not applied. The abstract says "the best core layout that we found", while the search never let an adapter use its idle cores for a second interrupt core. The omission matters, but the abstract names the program, the NFs, and the cost in cores, and warns that the order changes with the layout. §6.1 states the restriction.
- **K4:** not applied. The strongest missing baseline is a mixed chain over the mlx5 PMD. §6.4 says that it was not built and that it could beat every mixed chain in the paper.
- **K5:** not applied. No score is 2.0 or lower.

## 4. Recomputed numbers

I used small read-only scripts on `data/`. All of these match the paper.

| Claim | Recomputed | File |
|---|---|---|
| Transfer against copying, 1518 B, loss limit | 4.042 / 2.021 = 2.00× | `december28-trials.csv`, capacity-by-size |
| 64-byte scan | 3.026 / 1.814 = 1.67× | scan-depth |
| Full scan | 1.488 / 1.516 = 0.98× | real-chain-nf_router |
| Best layouts, 1518 B | 4.655 against 4.306 and 4.422: +8.1% and +5.3% | adapter-layout, layout-session-2 |
| Best layouts, 512 B | 3.980 / 4.188 = −5.0%, twice | xpm-layout-sizes, layout-session-2-rest |
| Classifier, 1518 B | 3.980 / 4.422 = −10.0% | classifier-layout |
| Lead over ONVM and FLASH | +6.2 to +14.8%, and +6.8 to +25.0% | same-program-* |
| Copy path at 256 B | 1.560 against 3.98 with the flag off, about −61% | `egress-inline-trials.csv` |
| Crash gaps | 85 ms for XPM, 2.2 s with the watchdog, 0 of 5 without | `december29-matched-crash.json` |
| Table 3 leads | All cells that I checked agree | `adapter-session-trials.csv` |

Cycles per packet times rate gives 29.7, 23.1, and 16.5 G cycles/s for XPM, the dedicated adapter, and the fused adapter. That is nine, seven, and five polling cores. The "CPU cycles" metric therefore counts cores and not work. §7 says so, but the abstract does not.

## 5. Abstract, sentence by sentence

| Sentence | Verdict | Evidence |
|---|---|---|
| Operators may want to chain two kinds of NFs | Accurate as worded | It is an assumption. No evidence of demand is given. |
| OpenNetVM and AF_XDP descriptions (two sentences) | Accurate | §2 |
| A mixed chain "must copy packets or track who owns each buffer" | Slightly misleading | §1 gives a third way: run the native functions inside ONVM, which needs neither. That is the paper's main baseline. |
| XPM lets compatible NFs share buffers with native NFs | Accurate, narrow | "Compatible" excludes NFs that use ONVM's shared tables (§3.2). "Native" means a callback in the manager process. |
| It transfers ownership instead of payload | Accurate | §3.2. The driver may still copy, as the abstract then says. |
| One host, one queue per port | Accurate | §5 |
| A zero-copy driver can still copy, and it copies small frames when transmissions back up (two sentences) | Accurate | §6.3.1 |
| Up to 61%, and the slow state lasts until a pool has drained | Accurate, incomplete | It drains only if the load falls below the slow rate. At 1.05 X and above it never ended within 8 s (§6.3.1). |
| Avoiding a copy pays **only** while the copy is the slowest stage | Accurate at the loss limit, misleading under overload | With a full scan the scanner is the slowest stage, yet transfer delivers 12%, 25%, and 41% more in three overloaded sets (§6.2, Figure 5, Table 17). |
| Doubles, adds two thirds, adds nothing | Accurate under the stated condition | The "nothing" follows a 10% back-off. Transfer passed both surveys at 2.25 Mpps offered, failed four of five trials at 2.205, and was then tested at 1.985. Copying passed at 2.021. |
| A second runtime costs CPU time more than speed | Supported only for the tested layouts | The adapters had idle cores that were not used (§6.1). |
| How the comparison was made | Accurate, but omits a key restriction | No tested adapter layout has a second interrupt core. |
| 5% less, the same, 5–8% more, 10% behind | Accurate | Each difference is one or two search steps. At 512 B XPM saturates 8–9% higher. |
| Up to twice the cycles and every core | Accurate | 1.25–1.99× in the data. |
| Leads ONVM by 6–15% and FLASH by 7–25% | Accurate | Table 6. FLASH is one forwarder and not a chain, as stated. |
| Orders can change, and ONVM on the DPDK driver was about twice as fast | First part accurate, second part lacks a condition | The factor is against the classifier on build 149, where XPM was slow. Against Table 6 it is about 1.2–1.7×, across builds. The omission hurts XPM and does not flatter it. |
| XPM recovers every buffer after a kill | Accurate for the tests | All audits balance. §3.4 describes a non-deferred path that can lose a frame. |
| An adapter resumes only once we add a watchdog | Accurate for SIGKILL | After SIGTERM the stock adapter resumes alone (§6.1). |

I call no sentence false.

## 6. Strengths

1. The paper is unusually honest. It reports where simpler designs win, lists failed predictions, and names sessions that disagree.
2. The driver study is good measurement work. The one-byte change, the flag, the counters, and the drain experiment together make a convincing case that the slow state holds itself up.
3. The comparison with adapters is the right one. Many papers would have compared only with copying or KNI.
4. The crash comparison separates design from polling intervals, and gives the adapter the same intervals (§6.1).
5. The data is complete enough to check every main table.

## 7. Weaknesses, in order of importance

**1. The adapters were not given their strongest configuration (§6.1, §6.3.2, Table 18).** The comparison fixes a nine-core budget. XPM uses nine cores, the dedicated adapter seven, and the fused adapter five. The paper itself finds that the shared interrupt core is the bottleneck, and that a second one raises the classifier chain from 2.320 to 4.260 Mpps at 64 B and from 2.943 to 3.572 at 1024 B (one session, in which the shared 64-byte rate was low). The adapters have room for this core and XPM does not. A lead of 5–8% could easily reverse. This affects the third finding directly, and the text gives it one sentence.

**2. The case for XPM over a fused adapter is thin (§1, §6.1, §6.2).** AF_XDP code must be ported in both designs. The fused adapter gives about the same rate with five cores. A 142-line watchdog with matched polling recovers in 102 ms against 81 ms. In the other direction XPM is worse, because a native crash stops the manager. What is left is that native code keeps an address-and-length callback. The paper does not show that porting to this callback is easier than porting to mbufs.

**3. The fastest results give up the reason for using AF_XDP (§2, §6.1, §6.4, §6.5).** §2 targets hosts that rely on XDP programs. The leads need a program that only redirects. With the classifier XPM is 10% behind at 1518 B and confirms no rate at 64 B. An overloaded XPM leaves Linux TCP 0.18–42 Mbps. For a host that only redirects, ONVM on the mlx5 PMD also keeps the kernel driver and is faster. The adapters are ONVM processes, so a mixed chain over that PMD looks like a small change, and it was not run.

**4. Large effects remain unexplained, and they exceed the effects that the paper claims (§6.4, Tables 3, 14, 20, Appendix H).** The same binary and XDP object change by about 45% between two kernel builds. The same O2A chain confirms 3.69 Mpps on one build and 2.36–2.90 on another. The PDR of XPM moves by 9–32% between sessions. Two host freezes and one host crash are reported without a cause. The copying mode falls to almost zero in the best layout. AF_XDP forwarding here reaches about 4 Mpps per queue, and the paper does not compare this with published mlx5 rates or test the effect of the translated IOMMU.

**5. The latency claim does not hold for real NFs (§6.1).** The text says that the p99 RTT of XPM and the fused adapter "is within 2% at every size". This holds for forwarding with the redirect program on 25 December. In `december28-trials.csv`, at a common 1.0 Mpps with the scanner, router, and monitors, XPM has 145.2 against 137.6 µs at 1518 B (+5.6%) and 110.2 against 103.1 µs at 64 B (+6.8%). With the classifier on 25 December it is 8–11% higher. The paper reports neither.

**6. Loss-limited differences are search steps (§5, Table 2, Appendices R and S).** In the best layouts at 512 B, XPM passes surveys at 4.51 Mpps, above the adapters, and is then reported 5% behind because one trial in five failed and the search fell by 10%. A finer search, or the MLRsearch method that the paper cites and does not use, would settle most of the disputed cells.

**7. The model contributes little prediction (§4, Appendix B, Appendix L).** Equation 2 restates the slowest-stage law with one fitted rate. The interrupt model does no better than a constant. Equation 3 needs two fitted times with no known cause, and an earlier size with the same packing predicts almost as well.

**8. "The kernel path sets the rate" rests on a weak comparison (§1, §6.4).** The introduction places XPM 2–4% below `xdpsock`. In its best layout, on a later kernel build, the same chain saturates at about 4.9 Mpps, some 15% above that reference. The reference is not a ceiling, as §6.4 admits, so it cannot show that the shared buffers cost nothing.

**9. The set of supported NFs is narrow and described inconsistently (§3.2, §6.2).** The motivation cites a 5G core on ONVM, but NFs that need shared tables are excluded. §3.2 lists four admitted NFs and omits the IPv4 router that §6.2 uses.

**10. Presentation.** The reader must track the build, program, layout, date, and search rule for each number. §6.1 needs a table for the layout results. The 75% lead with 200 ns of added work is an overload effect, and the loss-limited lead in Table 2 is 9%. The two should appear together.

## 8. Desk checks

| Check | Result |
|---|---|
| D1 length | Pass. The body ends on page 20. Reviewers need not read the 15 pages of appendices, and several claims depend on them. |
| D2 anonymity | Pass for the PDF. The crash data contains the string `amma_l2fwd`, which looks like a local machine or project name and should be removed from the artifact. |
| D3 AI use | Pass (§5). |
| D4 references | Pass for those I checked: RFC 9971, FLASH, MiddleNet, X-IO, Palladium, the mlx5 report, and the driver study exist. I did not check all 43. |
| D5 artifact declaration | Incomplete in the PDF. It says what is planned and not where it will be hosted. |
| D6, D7 | Cannot be checked from the material. |

## 9. Questions for the authors

1. What do both adapters deliver with a second interrupt core inside the same nine-core budget?
2. What does the fused adapter deliver over the mlx5 PMD with the same NFs?
3. What does XPM deliver when limited to five or seven cores?
4. Which change between kernel builds 149 and 163 restores the classifier rate? Does a second boot of each build agree?
5. Why does AF_XDP forwarding stop near 4 Mpps here? What happens with the IOMMU in passthrough mode?
6. Does recovery still balance when an NF is killed near the loss limit or in the slow state?
7. Can the stall of the copying mode occur with transfer if an ONVM NF drops heavily?

## 10. Fixes most likely to raise the score

1. Run the adapters with a split interrupt core in the best layouts (C4, and C1 if XPM still competes).
2. Run the fused adapter over the mlx5 PMD, and state plainly when AF_XDP is still the right choice (C4, C1).
3. Report the p99 RTT with real NFs and correct the "within 2%" sentence (C4, C7).
4. Repeat the disputed loss-limited cells with a finer search (C4).
5. Find the cause of the kernel-build effect, or repeat it over several boots (C4, C5).
6. Show one existing AF_XDP program ported to both interfaces, with the changed lines counted (C1, C2).
7. Move the layout results into a table and cut the numbers in §6.1 (C6).
