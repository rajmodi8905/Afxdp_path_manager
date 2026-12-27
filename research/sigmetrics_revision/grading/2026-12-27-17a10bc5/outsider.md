# Review: XPM: Zero-Copy Interoperability for Heterogeneous Network Function Chains

- Rubric version 1.0, paper commit 17a10bc5
- Role: SIGMETRICS reader from storage and distributed-systems performance evaluation. I know AF_XDP, DPDK and OpenNetVM by name only.
- I wrote no part of this paper and read no earlier review.
- Basis: the PDF only, all 25 pages with appendices. I did not open the data. "Recomputed" below means arithmetic on numbers printed in the paper.
- Confidence: 3. I am confident on evaluation and modelling, and less so on novelty.

## 1. Summary

XPM is a user-space manager that lets packet functions written for OpenNetVM and functions written to XPM's own in-process AF_XDP interface work on the same packet buffers without copying. It gives each buffer a permanent descriptor, a home pool and exactly one owner, and it reclaims buffers when an OpenNetVM function dies. The evaluation finds forwarding rates near those of a bare AF_XDP forwarder and near those of two adapter baselines. The price is about twice the polling CPU of the leaner adapter, and there is no capacity gain on the one realistic chain tested.

## 2. Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem | 2.5 | §1 motivates with scanner + encryptor + flow monitor. §6.3 and Table 5 run that chain, and transfer equals copying (16.15 kpps both at 1518 B). The need is argued (§2, "We target hosts that..."), not shown |
| C2 Novelty | 2.5 | The authors' own adapter runs the same four logical stages at similar rates (§6.2, Tables 3 and 4). §8 credits CNDP with the shared region, fixed header and home-pool return. What is left is the two kept interfaces plus audit and recovery across both |
| C3 Design | 3.5 | §3.2 to §3.4 state owners, invariants and the guard. 20 hardware kills and 5,000 fixture attempts (§6.7). Load is only 0.5 to 1.0 Mpps, and only OpenNetVM functions are killed |
| C4 Evaluation | 2.5 | The 1518 B lead over the adapter comes from unequal searches (9 rates vs 5) and a replay reverses it (§6.2). The order against OpenNetVM flips between kernels, cause unknown (§6.4). All of this is disclosed |
| C5 Modelling | 3.0 | Table 10 is a clean causal finding with six registered outcomes. The knee model works at a held-out size. The IRQ model loses to a constant (29.2% vs 28.1%, §6.6, Table 13) |
| C6 Presentation | 2.5 | Abstract and introduction give the problem and idea. §6 is organised by calendar date, search rule and XDP program, and has no single message |
| C7 Reproducibility | 3.0 | Many negative results and failed groups are reported (§6.2, §6.4, Appendices A and B). The artifact is "planned" (§5) |

Weighted total: 2.70. Caps: none. Total: **2.7, weak reject**.

## 3. Caps considered

- **K2, no.** I found no false headline claim, and the results that hurt the paper are in the body.
- **K3, considered for two sentences and not applied. Both are close.**
  - *"XPM confirms 6–8% higher rates ... in all three sessions."* The three confirmed-rate searches do agree (Table 4). The abstract leaves out the 20 December replay, which "favors the adapter" at 1518 B (3 of 5 passes vs 5 of 5), and the unequal search effort. A separate recheck at 3.96 Mpps goes the other way (5 of 5 vs 0 of 5, Appendix A). The same sentence already warns that the order changes at other sizes. I call it incomplete, not materially misleading.
  - *"Ownership transfer delivers 39–53% more 1518-byte packets than copying."* This is true for forwarding in both sessions (Table 1). The paragraph opens with "four forwarding NFs", but this sentence does not repeat the scope. The null result on the motivating chain appears only in §6.3, not in the abstract, introduction or conclusion. I charged this to C1.
- **K4, no.** A mixed chain over the kernel-bypass driver is the obvious stronger baseline. It is missing, but §6.4 says so and says it could win.
- **K5, no.** No criterion is at 2.0 or lower.

## 4. Desk checks

| Check | Result |
|---|---|
| D1 | Needs checking. The body ends on page 20, references fill 21 to 22, and pages 23 to 25 are technical appendices. If appendices count, the paper is over the limit |
| D2 | No names seen. The PDF prints commit hashes, including the authors' own builds 99941851 and 43ab24b (§6.7). If that repository is public, a search could identify the authors |
| D3 | Pass (§5, "Use of generative AI") |
| D4 | Not verified. I did not use the web |
| D5 | Partial. §5 lists what the artifact will hold but not where it will be |
| D6, D7 | Cannot be judged from the PDF |

## 5. The abstract, sentence by sentence

| # | Sentence (short) | Clear? | Supported by the body? |
|---|---|---|---|
| 1 | NFs are often chained on one host | Yes | Asserted, no citation |
| 2 | Some are written for OpenNetVM | Yes | Yes, §2 |
| 3 | Others use AF_XDP | Yes | Yes, §2 |
| 4 | Mixing needs copying or ownership tracking | Yes, the best sentence in the abstract | Yes, §2 and §3 |
| 5 | XPM runs both kinds in one chain | Reads broader than it is | Partly. "Standalone AF_XDP applications" are excluded (§7), so an existing AF_XDP monitor must be ported |
| 6 | Permanent mbuf and home pool | "mbuf" is undefined here | Yes, §3.1 |
| 7 | Compatible functions rebuilt from unmodified source | "Compatible" carries a lot of weight | Yes, for four named functions. Those that need OpenNetVM lookup tables are out (§3.2) |
| 8 | 3.75–4.00 Mpps, comparable to a forwarder at 3.76 | Yes | Yes, Tables 3, 4 and 8. It compares XPM's best of three sessions with one session of the forwarder, whose real limit is between 3.835 and 4.290 Mpps (§6.4) |
| 9 | A driver copy path lowers this at 128 and 256 B | Yes | Yes, Table 10. The controlled 128 B value there is 2.89, not 3.08 |
| 10 | 6–8% above the faster adapter in all three sessions | "Adapter" is undefined | Yes for the three searches. **Incomplete**: omits the replay that reverses the order and the unequal search |
| 11 | Transfer delivers 39–53% more than copying | "Slower XDP program" is undefined | Yes for forwarding. **Incomplete**: no gain on the realistic chain. The 53% follows a 10% back-off step, and against the rate just above it the gain is 38% (§6.1) |
| 12 | 1.9× cycles, and bypass 2.1× faster with one 64-byte NF | Hard to parse. "Fused adapter" is undefined, and an NF is not 64 bytes | Numbers yes. **Loose cause**: §6.2 says the ratio "mainly reflects how many cores poll". The 2.1× uses XPM's slower XDP program, which is not said |
| 13 | Most loss is at the NIC receive queue | Yes, and well scoped | Yes, Figure 8 and §6.6 |
| 14 | Every frame accounted for after 20 failures, 92.6 ms gap | Yes | Yes, Table 11. Load was 0.5 to 1.0 Mpps, and the audit runs at shutdown |

No sentence is false. Sentences 10, 11 and 12 each need one more clause.

## 6. Can an outsider follow it?

**After the abstract and introduction.** I can state the problem (two kinds of function, two buffer systems) and the idea (one buffer, two views, one owner). I cannot state the main result. I get "about as fast as X", "sometimes faster than Y", "twice the CPU of Z" and "half the speed of W", with no sentence that says when to use XPM.

**Terms that are undefined or defined too late**

- "Adapter", "fused" and "slower XDP program" in the abstract. The two adapter layouts are defined on p. 11.
- "Classifier" and "redirect-only": named on p. 1, but their cost first appears on p. 10. This is the most important switch in the evaluation.
- "XSK", "NAPI poller", "softirq", "memzone", "EAL" (pp. 2 to 3) and "skb" (p. 25).
- "Repaired PMD": used from p. 11. The repair is one sentence on p. 9.
- "Acquisition", "session", "campaign", "series" and "cohort" all seem to mean a batch of runs.
- "Confirmed" has a special meaning (all five of five trials pass) and is used in the abstract without it.

**Where I got lost**

- p. 5, Figure 3: the text says NATIVE or DPDK can return to FREE on a drop. The main diagram has no such edge.
- p. 9, "Search rules changed between campaigns": three rule sets with steps of 1, 5, 10 and 20%. I had to come back here for every table.
- pp. 11 to 12: results are named by date (17–18, 19, 20, 24 and 25 December). I drew my own table to follow §6.2.
- p. 13: the TCP paragraph gives percentages of conditions that are defined only in Appendix C.
- p. 14: one OpenNetVM function reaches 3.23 Mpps while four mixed functions reach 3.94. The reason is the XDP program, and the reader must work that out.
- p. 14, Table 8: the current AF_XDP PMD confirms 1.03 Mpps, while OpenNetVM on the authors' repaired older PMD reaches 3.86 (Table 7). The gap is not explained.
- p. 16, Figure 7: H1 is drawn at 3.93 Mpps, and the text says its bound is 1.58.
- p. 17: the predictions come in a set of five and a set of eight, and Appendix B then says the eight are not a held-out test.
- p. 18, Table 9: the control loses 0.002% in one row and 5.320% in another at the same size and load. The caption blames sessions. The text shows that the split rows use the classifier, and the program for the other rows is not given.

**Figures and tables**

- Figure 2 is very good. Figure 7 is clear and earns its place. Table 10 is the best result in the paper.
- Figure 1 is fine. Figure 4 adds little to the text.
- Figure 5 is hard to read, but it shows something important: passing and failing trials overlap at the same offered rate.
- Figure 6 has no visible error bars, does not name the XDP program, and leaves the three-function dip at 1024 B unexplained.
- Tables 3 and 4 should be one table with the search effort shown.

**One message?** No. I count four papers: an interoperability system, a comparison of adapters, a study of a driver copy path, and a capacity model that mostly fails.

## 7. Same configuration, different numbers

| Configuration | Rates in the paper (Mpps) | Explained? |
|---|---|---|
| Mixed, redirect, 64 B | 3.62, 1.76, 3.94 (Table 4); passes at 3.618 (Appendix A) | Yes, a one-trial search error |
| Mixed, redirect, 128 B | 3.20, 2.19, 3.08 (Table 4); 2.89 (Table 10) | Partly, by the copy path |
| Mixed, redirect, 1518 B | 3.67, 3.96, 4.00 (Table 4); 3.69 (§6.3, program not stated) | No. The spread is 9%, more than the claimed 6–8% lead |
| Mixed, classifier, 64 B | 2.81, 2.94, 3.01; 2.32 as the IRQ control (§6.6) | "The control is low", no cause |
| Mixed, classifier, 1518 B, both 25 Dec | 2.811 (Table 1), 2.624 (Table 3) | Yes, the back-off step |
| XPM, one OpenNetVM NF, 64 B | 4.21, then 3.234 | No. "We have not isolated its cause" |
| XPM, one OpenNetVM NF, 1024 B | 2.911 (§6.4 bypass), 3.234 (Table 7, a day later) | No. The ratio is one 10% step. With 3.234 the bypass ratio is 1.7×, not 1.9× |
| XPM, one native NF, 64 B | 4.67 (Figure 6), 3.751 (Table 7) | Kernel version noted, no cause |

Several rates sit exactly on a search grid: 3.758 = 0.98 × 3.835 (three sizes of xdpsock), 1.836 = 0.9 × 2.040, 3.858 = 0.9 × 4.287, 2.911 = 0.9 × 3.234. In the bounded-search tables a difference of about 10% can be one search step. That covers the FLASH comparison and part of the 64 B OpenNetVM comparison.

**Checks that passed.** From the printed tables I reproduced 38.9% and 53.1% (copying), +6.1, +7.6 and +7.9% (adapter), 1.88× (cycles), 2.13× (bypass), all six percentages in Table 7, both model errors (10.7% and 29.4% from rounded entries), and H3 at 300 and 400 ns.

## 8. Strengths

1. The ownership design is clear and careful. One owner per buffer, two stated invariants, a boundary check, and a recovery path that considers a crash between dequeue and tagging (§3.4).
2. The driver copy-path study (Table 10) is excellent performance work: a mechanism, a byte boundary (256 vs 257), a flag that removes it, and outcomes registered in advance.
3. The paper reports a great deal against itself: the lost replay, the failed IRQ model, the reversed OpenNetVM order, and the faster bypass platform.
4. Service demand falls from 634 to 97 ns as load rises (§6.6). The lesson, to measure batched polling stages near saturation, carries over to storage stacks.

## 9. Weaknesses, most important first

1. **The motivating case shows no benefit, and the paper buries it.** §1 opens with scanner, encryptor and monitor. In §6.3 and Table 5, transfer and copying confirm the same rate. At 1518 B that is 21.5 kpps offered, about 186 times below the forwarding rate, so the handoff cannot matter. The adapters were not run on it. The abstract, introduction and conclusion do not report the outcome. The second motivation, sharing the NIC with the host, also lacks support: idle XPM costs TCP 20 to 37% of its goodput, loaded XPM leaves 0.18 to 42 Mbps, and no load below XPM's limit was tested (§6.3, Table 14).

2. **The case for XPM over the fused adapter is not made.** The adapter runs the same four stages at rates the authors call within session variation, with about half the CPU (15.0 vs 28.1 billion cycles per second, §6.2). There is no comparison at equal cores, no latency comparison with the adapters, and no recovery comparison. XPM's native interface also needs a port (§7), as the adapter does. What remains is recovery and a choice of XDP program, and neither is measured against the adapter.

3. **Throughput differences are close to the resolution of the method.** A confirmed rate needs five of five passes, so it is an extreme-value statistic with no interval, on trials that Figure 5 shows overlapping the threshold. Search effort differs between systems in the same table (§6.2). Back-off steps are 10% in Table 1 (25 December), Table 7 and Table 8. Three sessions with the same sign are weak evidence (one-sided p = 0.125), and the replay disagrees.

4. **The environment is not under control.** After a minor kernel update one XPM configuration lost 23% and its baseline 4%, which reversed the ranking against OpenNetVM (§6.4). The cause is unknown. Figure 6 still comes from the older kernel. Table 7 then compares XPM with its slower XDP program against baselines with a fast one, although XPM has a fast one. That table cannot say whether XPM itself is slower.

5. **The model does not explain the main result.** Equation 1 is 1.6 to 7.5 times too low with low-load demands and 2.6 times too loose with high-load demands (10.28 vs 3.88 Mpps, §6.6). Equation 3 loses to a constant (Table 13). The knee test succeeds mostly because added delay dominates the prediction, as the authors say. A reader still cannot predict the ceiling near 4 Mpps for a new chain.

6. **"Cycles per packet" counts polling cores.** Cycles times rate gives a constant 6.0 and 21.0 billion per second for one and four native functions (§6.5). The abstract presents the 1.9× as the cost of separate runtimes. The dedicated adapter has more processes than the fused one and costs 1.45×, so runtime separation is only part of it.

7. **One host, one NIC family, one queue, frames up to 1518 B.** Real deployments scale with queues, and the paper does not test that.

8. **A wrong inference in §6.4.** "The gap is therefore the cost of receiving through the kernel's XDP path." OpenNetVM over AF_XDP reaches 3.858 Mpps on the same path, so part of the gap belongs to XPM or its classifier. The next clause concedes that the gap mixes causes.

## 10. Questions for the authors

1. When should an operator choose XPM over the fused adapter? Please give one scenario with a measured benefit.
2. How do XPM and the adapters compare at equal core counts, for example with a second queue on the cores the adapter leaves free?
3. What do the adapters do on the scan, encrypt and monitor chain, and when one of their functions is killed?
4. At what per-packet function cost does the gain from ownership transfer disappear? §6.6 already has the tool to answer this.
5. The driver copies frames of up to 256 B. Why are 64 B frames not affected? Is the adapters' 2.36 Mpps at 128 B the same effect, and does their gap to XPM close with the flag off?
6. Which XDP program do Figure 6, Figure 8, the first three rows of Table 9 and the independent chains use?
7. How much TCP goodput survives with XPM at 50% of its limit?

## 11. Fixes most likely to raise the score

1. **Realistic chain (C1, C4).** Run the adapters on it, add a lighter function, and plot the transfer gain against function cost. State the null result in the abstract or introduction.
2. **Equal search and an interval (C4).** Rerun XPM and both adapters with one search rule, more sessions and a fitted loss curve. Report the spread across sessions.
3. **XPM redirect-only in Table 7 (C4).** This removes a self-made confound.
4. **Recovery and latency against the adapter (C2, C4).** Recovery is the most distinctive claim and has no comparison.
5. **One message (C6).** For example: "Two runtimes can share buffers at the kernel receive ceiling, and the price is polling cores." Put one table of configurations, programs and kernels at the start of §6, and move dates to the appendix.
6. **Lead the analysis with Table 10 (C5).** Test the adapters with the flag off, and shorten the IRQ model.
7. **Abstract wording (C6).** Sentence 10: add that a fixed-rate replay did not confirm the order. Sentence 11: add "when NFs only forward". Sentence 12: say that the ratio reflects polling cores.

## 12. What I would take home

Measure the service demand of batched polling stages near saturation. Do not use cycles per packet to compare polling systems. Check whether a "zero-copy" driver quietly copies small buffers when its queue is deep. These three lessons are useful outside networking, and the paper would be stronger if it led with them.
