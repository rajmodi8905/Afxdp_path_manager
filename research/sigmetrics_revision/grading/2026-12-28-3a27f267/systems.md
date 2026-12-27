# Review: XPM, Zero-Copy Interoperability for Heterogeneous Network Function Chains

- Reviewer role: systems and networking (NFV, DPDK, AF_XDP, NIC drivers)
- Paper commit: 3a27f267. Rubric version 1.0
- Involvement: I wrote no part of this paper. I read no earlier review or score.
- Confidence: 4
- Materials: the full PDF with appendices, the files in `data/`, and public web pages for prior work

## 1. Summary

XPM is a user-space manager that gives every AF_XDP UMEM frame a permanent DPDK mbuf, so that rebuilt OpenNetVM (ONVM) secondary processes and functions inside the manager can pass one frame along a chain without copying it, and so that the frames of a killed ONVM process can be reclaimed. The paper then measures one host with one queue per port. It finds a rate of about 4.1 Mpps set below user space, a small-frame copy path in the mlx5 driver, similar rates but 1.9x the cycles of a simpler adapter, and no capacity benefit on its own scan, encrypt and monitor example. The reporting is unusually candid, but the case for XPM over the adapter rests on a recovery advantage that was never measured against the adapter, and the main driver finding was largely public in 2022.

## 2. Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem and significance | 2.5 | §1 motivates with a scanner and encryptor feeding a native monitor. On that chain transfer gives no capacity gain (Table 6) and the adapters were not run (§6.2). The adapter needs no change to the scanner or encryptor either. Only recovery is shown there (§6.6). |
| C2 Novelty | 2.5 | Mempool-to-UMEM zero copy has been in DPDK since 19.11, and CNDP has per-frame headers and home-pool return (§8). New: one chain that crosses runtimes, plus owner-tag recovery. §6.1 says the protocol could be added to an adapter. The driver copy path and its workaround were reported publicly in October 2022, uncited. |
| C3 Design and correctness | 3.0 | §3.2 to §3.4 give states, a guard, a grace period and tags. 20 live kills and 5,000 fixture attempts. No kill near capacity or above 64 B, the audit runs only at shutdown, and deferred drops are tested against a model of the manager (§6.6). |
| C4 Evaluation soundness | 2.5 | §6.4 compares unmatched XDP programs and its order against ONVM reversed between campaigns. XPM's own rates moved 20 to 29% between kernels with no cause found. One queue, one host. All of this is disclosed. |
| C5 Modelling and insight | 3.0 | The copy path is confirmed by a flag change and a 257-byte control (Table 7). Equation 3 is post hoc and only 4 cells test its copying term. The registered IRQ model loses to a constant on both sets (Appendix B). |
| C6 Presentation | 2.5 | An expert can follow it. The abstract carries about 15 numbers, there are 16 tables, and results are organised by session date. The same configuration appears at 2.62, 2.81, 2.90 and 3.69 Mpps. |
| C7 Reproducibility and integrity | 3.5 | The supplied data reproduce most headline tables, and failures and negative results are reported. The PDF only describes a planned artifact and never names the driver flag. Some results have no raw data in the inputs (Figure 8, Table 5, the 5,000-attempt fixture). |

Weighted total 2.7. **Total after cap K3: 2.5, weak reject.**

## 3. Caps

**K3 applies.** The abstract says that on chains with one kind of NF, XPM "is 10-29% slower than frameworks built for that kind, though an earlier campaign gave the opposite order against OpenNetVM". Both halves hold only for ONVM **over AF_XDP**, and the abstract leaves that out. The abstract itself introduces OpenNetVM as a platform on the DPDK packet library. Against ONVM on its direct mlx5 PMD, the paper measures 3.234 against 6.891 Mpps at 64 B and 2.911 against 5.512 Mpps at 1024 B (§6.4). XPM is therefore 53% and 47% slower. A reader with existing ONVM NFs, who is the paper's target, would take 29% as the worst case and might think XPM once beat OpenNetVM. §1 and §6.4 state the factor of two, so this is an omission in the abstract and not concealment. Adding "over AF_XDP" and the 2x figure would remove the cap.

Caps considered and not applied:
- **K2.** No abstract number is false. The recomputed values match.
- **K4.** The likely strongest mixed-chain baseline, ONVM with fused functions over the mlx5 PMD, is missing, but §6.4 says so.
- **K5.** No criterion is at or below 2.0.

## 4. Recomputed numbers

All from `data/`, with separate scripts except where noted.

| Claim | Paper | Recomputed |
|---|---|---|
| Saturated redirect rate, 64 and 384 to 1518 B | 4.11 to 4.15 Mpps | 4.111 to 4.146, **two 5 s trials per size, one session** |
| Saturated xdpsock | 4.23 to 4.29 | gaps of 2.4, 2.3 and 3.6% (authors' script) |
| Transfer over copying at 1518 B | 38 to 39% | 2.902/2.089 = +38.9%; 2.811/2.040 = +37.8% |
| Cycles against the fused adapter, common load | 1.9x | 1.86, 1.87, 1.87 and 1.88 at the four sizes |
| Single-kind gaps | 10 to 29% | 10.3% (FLASH, 64 B) to 28.6% (four ONVM NFs, 1024 B) |
| Recovery gap | 92.6 ms, 50.8 to 103.5 | 92.6, 50.8 to 103.5; zero unaccounted frames in 20 of 20 |
| IRQ model against constant, mean absolute error | 10.8 against 9.0, 29.2 against 28.1 | same |
| Copy model, worst unused cell | 3.7% | 3.66% (authors' script) |
| Out-of-buffer ratio, 13 lossy runs | 1.01 to 1.17 | 1.010 to 1.167 |

The arithmetic is sound. My objections concern design, conditions and interpretation.

## 5. The abstract, sentence by sentence

| Sentence | Verdict | Evidence |
|---|---|---|
| Operators may want two kinds that "do not interoperate" | **Overstated** | DPDK's AF_XDP PMD already puts ONVM on AF_XDP, and the paper's own adapters run mixed chains on it (§6.1). No evidence of operator demand is given. |
| OpenNetVM and AF_XDP descriptions | Accurate | §2 |
| A mixed chain "must copy packets or track who owns each buffer" | **Overstated** | §1 itself gives a third route: run the native functions over mbufs, where the existing mempool does this work. |
| XPM lets compatible ONVM NFs share buffers with native NFs written to its interface | Accurate | "Native AF_XDP NF" here means a function inside the manager. Existing AF_XDP programs must be ported (§2). |
| Permanent descriptor, home pool, ownership transfer, reclamation | Accurate | §3 |
| "We measure ... on one host" | Accurate | §5 |
| 4.14 Mpps at 64 B and from 384 to 1518 B | Accurate, incomplete | Two 5 s trials per size. It also depends on one core serving both ports' interrupts, a condition the abstract omits. |
| 4.23 to 4.29 and 4.6 Mpps references | Accurate | Separate sessions, as stated |
| Backlog makes mlx5 copy from 128 to 256 B | Accurate | `egress-inline-trials.csv` |
| Copying persists, removes up to 62%, disabling restores the rate | Accurate | 1.56 against 4.14. Persistence is inferred from trial totals (§6.3.1). Saturation with the flag off is 3.98 to 4.00 Mpps. |
| The model, fitted after the tests, matches the loss | Accurate | Four cells test it |
| 38 to 39% more 1518-byte packets, none with encryption | Accurate, selective | This is the best size. Gains are 5 to 18% at 512 B, 0 at 256 B, and 0 or negative at 64 B (Table 4). |
| Similar loss-limited rates, 1.9x the cycles | Mostly accurate | At 128 B XPM leads by 37% and 30% in two sessions. One 64 B session has it 51% behind (Table 3). |
| 10 to 29% slower on single-kind chains, earlier order opposite | **Misleading** | See K3 |
| 20 trials, every buffer accounted for, 92.6 ms | Accurate, incomplete | 64 B at 0.5 or 1.0 Mpps, audited at shutdown. The median pools ONVM-only chains (52 ms) with mixed ones (91 and 95 ms). |

I call no sentence false.

## 6. Strengths

1. **Candour.** Failed predictions, a reversed ordering, a 1.9x cost and a missing benefit on the motivating chain are all in the main text.
2. **A careful intervention.** Registered outcomes, a one-byte control and a flag change give a convincing cause for the 128 to 256 B loss (Table 7).
3. **A clear protocol.** The ownership states, home-pool rule, boundary guard and epoch-based ring retirement are described well enough to review.
4. **Useful measurement advice.** Cycles per packet on polling systems count cores, and a loss-limited rate can measure a slow state (§7).
5. **Data that agree with the text** wherever I checked.

## 7. Weaknesses, in order of importance

**W1. The advantage over the adapter is not measured (§6.1, §6.6).** The paper concedes that throughput is similar and CPU cost is 1.9x. What remains is supervised recovery. For the adapters this is "establish[ed] from its source", with no kill experiment. The paper adds that the same protocol could be added to an adapter. The trade also runs the other way: a crashing native function stops one ONVM process in an adapter, but the whole manager and both chains in XPM. The second stated reason, keeping a native interface, is weak, because existing AF_XDP applications must be ported anyway. The monitor needs writing to XPM's holder interface or to mbufs, and the paper does not show that one is easier. The central question, when anyone should choose XPM, therefore has no experimental answer.

**W2. The evaluation does not support the motivating scenario (§1, §6.2, §6.5).** Transfer brings nothing on the scan, encrypt and monitor chain, and the adapters were never run on it. The case for AF_XDP over the faster mlx5 PMD is sharing the host with kernel traffic and XDP programs. Yet an idle XPM socket costs TCP up to 37% of its goodput, and a loaded one leaves 0.18 Mbps on the shared queue and 42 Mbps on a Linux-owned queue (Table 14). XPM was tested there only above its own limit. The abstract does not mention the TCP result. No experiment uses an XDP program that does useful work, and the classifier alone costs about a quarter of the saturated rate (4.14 to 3.06 Mpps).

**W3. The driver finding is largely known, and the prior reports are not cited (§6.3.1, §7).** In October 2022 a user reported on the xdp-newbies list, and in issue 61 of `xdp-project/bpf-examples`, that zero-copy AF_XDP transmit on a ConnectX-6 slowed at 128 and 256 B. He attributed it to mlx5 multi-packet descriptors copying small packets, and fixed it with `xdp_tx_mpwqe off`. The public artifact of his group's paper, "Are Kernel Drivers Ready For Accelerated Packet Processing Using AF_XDP?" (IEEE NFV-SDN 2023), includes a patch that disables this inlining. I did not obtain that paper's full text. What remains new here is the backlog trigger, the persistence under load, the 257-byte control and the cost model. That is worthwhile, but contribution 3 and the first lesson in §7 must be restated against this work.

**W4. XPM's own rates are unstable by as much as the effects claimed (§6.2, §6.4, Appendix A).** The following use the same frame size and XDP program on the two kernel builds:

| Configuration | Earlier | Later | Change |
|---|---|---|---|
| One ONVM NF, 64 B | 4.21 | 3.234 | -23% |
| One native NF, 64 B | 4.67 | 3.751 | -20% |
| Mixed O2A, 1518 B | 3.69 | 2.62 to 2.90 | -21 to -29% |
| ONVM only, 64 B, offered 4.234 | passes | 20% loss | |

Placement may differ between some of these campaigns. The ONVM over AF_XDP baseline did not fall in the same way, so the order reversed. The paper rules out its own code change and stops. A boot into build 138, or a redirect-only XPM run, would test the obvious explanations. Until then the 10 to 29% figure describes an undiagnosed regression and an unmatched XDP program, not the architecture.

**W5. The reported limit is a placement and queue choice (§6.3.2, Table 8).** One core on NUMA node 2 serves the receive interrupt of one port and the transmit interrupt of the other, while the datapath runs on node 3. Giving the transmit interrupt its own core raises the 64 B classifier rate to a **confirmed** 4.26 Mpps. That is above the 4.14 Mpps **saturated** rate of the faster program in the shared layout, although the sessions differ. The best combination, redirect with split interrupts, was not measured, and neither the abstract nor the first finding in §1 says that the headline rate depends on the shared core. The study is also single-queue: 4.14 Mpps is under 3% of 64-byte line rate on a 100 GbE port. "The kernel path sets the rate, not the shared buffers" may not hold with several queues, where a shared allocator, crossing rings and single manager threads could become the limit.

**W6. The CPU comparison is not made at equal cores (§6.1).** The fused adapter burns 14.9 to 15.2 billion cycles per second and XPM 28.0 to 28.3. The adapter leaves about four cores of the shared budget idle. The operator's question is what each design delivers per core budget, for example a second adapter queue on those idle cores. The comparison as run favours XPM.

**W7. The models are thin and disagree (§4, §6.3.1, Appendix B).** Equation 3 treats copying as a separate resource, because a shared core would add the copying and XDP times. Appendix B adds the two interrupt demands on that same core. The paper has not identified what copying saturates, and 160 ns per cache line is very slow for a copy. A likely candidate is a read miss from an interrupt core on another NUMA node, in which case the 62% figure depends on placement. The paper does not discuss this. Trials at 128 B that exceed Equation 3's 3.12 Mpps exist in earlier sessions (up to 3.74), with unchecked counters.

**W8. The intervention is not fully described (§6.3.1).** The paper says that "one driver flag disables the path" and never names it. The registration file shows that it is `xdp_tx_mpwqe`, which turns off multi-packet descriptors altogether, not only the copying. The 257-byte control supports the conclusion, but the wider change should be stated. After finding a default that costs up to 62%, the paper also keeps it for every other 128 and 256 B comparison, including the adapters, without checking their copy counters.

**W9. Search artefacts remain in the tables.** Table 2 gives classifier XPM at 1518 B as 2.624 Mpps. Table 4 gives the same configuration on the same day as 2.811. The data show why: one of five trials at 2.916 lost 0.12% and the search stepped down 10%. The paper explains other such cells but not this one. Rows of Table 2 also differ in the number of survey rates, from five to nine at 1518 B.

**W10. Recovery is tested gently.** Loads are 0.5 and 1.0 Mpps at 64 B, about a third to just over half of what those chains sustain. Packets lost per failure are not reported (about 90,000 at 1 Mpps). There is no test at large frames, near saturation, with repeated failures, or of the effect on other chains while the manager parks healthy NFs.

## 8. Questions for the authors

1. What happens to an adapter's buffers and throughput when its NF is killed with SIGKILL under the §6.6 workload?
2. What do redirect-only XPM and split interrupts deliver together, for XPM and for both adapters?
3. Does booting build 138 restore the December 12 to 16 rates with the current binary?
4. Does the 160 ns per line change when the interrupt core sits on NUMA node 3?
5. How does the fused adapter perform with a second queue on the cores it leaves idle?
6. What does a native function gain from the holder interface that it would lose over mbufs?
7. How do your findings differ from the 2022 report and the 2023 NFV-SDN study of mlx5?

## 9. Desk checks

| Check | Result |
|---|---|
| D1 length | Pass. Technical content ends on page 20. Appendices follow the references. |
| D2 anonymity | Pass on what I saw |
| D3 AI use | Pass, §5 |
| D4 references | Pass for the entries I checked (FLASH, the ICC 2024 latency study, MiddleNet, the mlx5 commit, DPDK 19.11 notes). I did not check every entry. |
| D5 release declaration | **Fail in the PDF.** §5 lists a planned package but not what is public on acceptance or where it will be hosted. |
| D6, D7 | Cannot be judged from the PDF |

## 10. Fixes most likely to raise the score

1. **Kill an adapter NF** on the §6.6 workloads and report buffers lost, outage and recovery (C1, C2, C4).
2. **Run both adapters on the scan, encrypt and monitor chain**, ideally with hardware AES so that the encryptor does not hide everything else (C1, C4).
3. **Correct the abstract**: "over AF_XDP", and ONVM on its kernel-bypass driver at about twice XPM's rate. This removes K3.
4. **Rerun §6.4 with redirect-only XPM, and on both kernels** (C4, C6).
5. **Measure redirect with split interrupts, and at least two queues**, for XPM and the fused adapter at equal cores (C4, C5).
6. **Cite the earlier mlx5 reports**, name the flag, and claim only the trigger, persistence and cost model (C2).
7. **Test the copy cost with the interrupt core on the NIC's node**, to identify the resource behind Equation 3 (C5).
8. **Cut the abstract to three or four results** and move session history to an appendix (C6).

## 11. External sources used

- https://github.com/xdp-project/bpf-examples/issues/61
- https://yhbt.net/lore/xdp-newbies/feb90fb7-31e3-b111-76d7-a8df3420253e@kit.edu/
- https://github.com/jalalmostafa/afxdp_perfeval
- https://ieeexplore.ieee.org/document/10329590/
- https://doc.dpdk.org/guides-23.11/rel_notes/release_19_11.html
- https://doc.dpdk.org/guides-20.05/nics/mlx5.html
- https://www.sigmetrics.org/sigmetrics2027/pages/cfp.html

## 12. JSON

See `systems.json` beside this file.
