# Review: XPM: Zero-Copy Interoperability for Heterogeneous Network Function Chains

Reviewer role: non-specialist SIGMETRICS reader (performance evaluation of storage and distributed systems). I know AF_XDP, DPDK and OpenNetVM only by name. I wrote no part of this paper.
Paper commit: 0fb73c51. Rubric version 1.0. Confidence: 3 (I know the evaluation method, not the technology).
Basis: the PDF only, with its appendices. I did not open any data, artifact or earlier review. "Recomputed" below means arithmetic on numbers printed in the paper.

## 1. Summary

The paper presents XPM, a manager that lets OpenNetVM (ONVM) network functions and functions written to XPM's own AF_XDP interface process the same packet buffers on one Linux host, by tracking which function owns each buffer and reclaiming buffers when an ONVM function dies. A measurement study on one machine finds that forwarding chains saturate at about 4.1 Mpps in the kernel's receive path, that the mlx5 driver copies frames of up to 256 bytes under backlog and cuts capacity by up to 62%, and that sharing beats copying by about 38% only for 1518-byte forwarding. In the authors' own motivating chain (scan, encrypt, monitor) sharing gives no throughput benefit, a simpler adapter reaches similar rates with about half the cycles, and the one advantage left to XPM over that adapter, recovery after a crash, is shown for XPM but not compared with anything.

## 2. Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem and significance (15%) | 2.5 | Motivating chain gains nothing over copying (Table 6) and was not run on the adapters (§6.2). Need rests on one hypothetical operator (§1). Existing AF_XDP programs must be ported anyway (§2) |
| C2 Novelty (20%) | 3.0 | Shared UMEM, per-frame descriptors and home-pool return are credited to CNDP (§1, §8). New: binding to unmodified-source ONVM processes plus cross-runtime recovery (§3.4). Copy path and workaround were known [15, 22]. Its persistence is new (§6.3.1) |
| C3 Design and correctness (10%) | 3.5 | State machine and two invariants (§3.2, Fig. 3), 20 kill trials and 5,000 randomised fixture attempts (§6.6). But moderate load, 64 B and one crossing direction only, and the transition checker's results are not reported |
| C4 Evaluation soundness (25%) | 3.0 | Adapter and copying results repeated (Tables 3, 4) and gaps disclosed. But Table 9 has an unmatched XDP program, FLASH is one session, recovery has no baseline, one host and NIC |
| C5 Modelling and insight (15%) | 3.0 | Copy path confirmed by intervention (Table 7) and rate × delay equals the pool (§6.3.1). Eq. 1 misses by 1.6-7.5× (§6.3.3), and the interrupt model does not beat a constant on new settings (App. B) |
| C6 Presentation (10%) | 2.5 | Same-day, same-chain rates conflict, one admitted as unexplained (Tables 4 and 17). About 20 numbers in the abstract. §6.1-§6.4 can only be read by tracking dates and kernel builds |
| C7 Reproducibility and integrity (5%) | 3.0 | Failed predictions, failed trials and adverse sessions are reported (App. A, B, J, K). The artifact is "planned" (§5), with no location |

I fixed each score before computing the total. Weighted total: 2.9.

### Why not higher or lower

- **C1.** Anchor 2 partly fits because the paper's own case shows no performance benefit. Anchor 3 partly fits because the problem is plausible, and ten recovery trials do use the scan-encrypt-monitor chain (§6.6).
- **C2.** The combination gives a capability no compared system is shown to have. I did not go above 3 because §6.1 says "the same protocol could be added to an adapter", so the mechanism does not depend on the paper's main design choice.
- **C3.** The protocol and invariants are precise (anchor 4). The test load is well below capacity and covers one direction (anchor 3).
- **C4.** I considered 2.5, because the 10-29% gaps in the abstract come from an unmatched comparison. Anchor 3 names exactly this case when it is disclosed, and both the abstract and Table 9 disclose it.
- **C5.** The copy-path study alone would merit 3.5. The main limit, about 4.1 Mpps in the kernel path, is located but not explained, and the models meant to explain it fail.
- **C6.** Individual sentences are clear and Table 1 helps. The problem is density, reconciliation of numbers, and the number of messages.

## 3. Caps

None applied.

- **K1:** nothing suggests fabrication. The paper reports a lot against itself.
- **K2:** every abstract number I could recompute agrees with the body.
- **K3:** considered for two sentences (the 38% gain, and "most loss occurs at the NIC receive queue"). Both omit a condition. Neither reverses in the body, so I do not call them materially misleading. See section 5.
- **K4:** the strongest missing baseline is a mixed chain over the NIC's own DPDK driver. The paper says that it did not build it and that it "could outperform every mixed chain we measured" (§6.4). Disclosed, so no cap.
- **K5:** no criterion is at 2.0 or lower.

## 4. Desk checks

| Check | Result |
|---|---|
| D1 | Body ends on page 20, references on 21-22, appendices on 23-28. Passes if appendices do not count. Six appendix pages carry evidence the body needs, so confirm the rule |
| D2 | Pass on the PDF. Build hash 99941851 (App. A) could identify a public repository |
| D3 | Pass. AI use is described in §5 |
| D4 | Not verified, since I did not use the web. References [2] and [3] are run together on page 21 |
| D5 | Fails on the PDF: §5 says what a "planned artifact package" includes, but not where it will be |
| D6, D7 | Cannot be judged from the PDF |

## 5. The abstract, sentence by sentence

| # | Sentence (shortened) | Clear? | Supported? |
|---|---|---|---|
| 1 | Operators may want to combine two kinds of NF | Yes | Argued only. "May want" is accurate |
| 2-4 | What ONVM and AF_XDP are, and that their descriptors and pools differ | Yes, well done for an outsider | Yes (§2) |
| 5 | A chain with both must copy or track ownership | Yes | Yes, but it omits the third option, the adapter, which appears only in paragraph 3 |
| 6 | XPM lets compatible ONVM NFs share buffers with NFs "written to its in-process interface" | Partly. "Compatible" is undefined, and a reader may miss that existing AF_XDP programs do not qualify | Yes (§2, §3.2) |
| 7 | Binds buffers, transfers ownership, reclaims after failure | Yes | Yes (§3, §6.6) |
| 8 | Measured on one host, one queue per port, one interrupt core | Yes, and good to state | Yes (§5) |
| 9 | When NFs only forward, most loss is at the NIC receive queue | Yes | Supported but over-general. The main evidence is 13 lossy runs on the earlier kernel with the slower program (§6.3.2, Table 1). In a later set the match holds in the median, with a minimum ratio of 0.17 |
| 10 | Saturates at 4.11-4.15 Mpps at 64 B and 384-1518 B | Mostly. "Redirect-only XDP program" means nothing yet | Yes, but 384 and 768 B can only be read off Fig. 5. It skips 128 B, which saturates at 3.01-3.04 Mpps |
| 11-12 | 192 and 256 B hit a second limit, the driver copies, up to 62% lost | Yes | Yes (Table 7, Fig. 5). Omits that copying also costs 25% at 128 B (4.00 to 3.01 Mpps, §6.3.1). The conclusion says "128 to 256 B" |
| 13 | Disabling the copying avoids the loss | Yes | Yes (Table 7). The flag also disables multi-packet descriptors, and the 257-byte test covers that confound |
| 14 | Sharing pays off only in some chains | Yes | Yes |
| 15 | At least 38% more 1518-byte packets than copying in both sessions, none when encryption limits | Yes | Supported with an omitted condition. It was run only with the slower classifier program (§6.2). It is the best of five sizes: at 512 B the gain is 18% and 5%, at 256 B nil, at 64 B nil or negative (Table 4) |
| 16 | An adapter uses about half the cycles, and neither design leads everywhere | Partly. There are two adapters, and only the fused one uses half (the other uses 77%) | Yes (Tables 2, 3) |
| 17 | One kind of NF: 10-12% slower than FLASH, 16-29% slower than ONVM over AF_XDP, earlier 3-6% faster | Hard. Three ranges, two systems, two campaigns and a program caveat in one sentence | Arithmetic is right (Table 9). It does not say that in the mixed chain the slower program alone costs 26% (4.14 to 3.06 Mpps), as much as most of these gaps |
| 18 | ONVM on the NIC's DPDK driver is 1.7-2.1× as fast | Yes | Yes, one session (§6.4) |
| 19 | 20 kill trials, every buffer accounted for, 92.6 ms gap | Yes | Yes (Table 11). "Accounts for" is the audit at shutdown, and packet loss during the gap is not given |

I call no sentence false or unsupported. Sentences 9 and 15 need their missing conditions, and 10 to 12 need 128 bytes.

## 6. Reading as an outsider

**After the abstract and introduction only.** I can state the problem (two kinds of packet function use incompatible buffers) and the idea (give each buffer both descriptors and pass ownership). The main result is harder. The introduction lists four findings, then three contributions, and §7 lists three different lessons. The sentence that helped most is "XPM is therefore not a faster way to forward packets" (page 2). It should come much earlier.

**Is there one message?** No. I count three papers: an interoperability system, a driver-behaviour study, and a benchmarking-method report. The second is the most interesting to this community, and it does not need XPM.

**Where I got lost**

| Page | What happened |
|---|---|
| 2 | "Four findings" refer to "the later kernel", "classifier program" and "campaigns" before any of them exists for the reader |
| 3 | A2O, O2A, softirq, NAPI poller, XSKMAP, EAL and memzone in one page. The first two are at least expanded |
| 5 | Boundary guard: "external reference count one", "single segment". I accepted it without understanding why these rules suffice |
| 7 | §3.4 describes three recovery paths (rings, private frames, deferred drops) in prose. The order of steps needs a figure |
| 8-9 | Equation 3 appears five pages before the phenomenon it models |
| 9-10 | Survey, confirmation, group, trial, session and campaign are used without one definition list. "Censored" is not defined |
| 10 | "Repaired AF_XDP PMD": what was broken, and does the repair change the baseline's speed? §5 lists patches but does not connect them to this name |
| 11-12 | I had to reread §6.1 to learn that XPM leads at all sizes on two dates, and why that is still "similar" |
| 13 | "Copying" now means the crossing's copy, while "the driver limits both modes" refers to a different copy explained a page later |
| 16 | Table 8, "Generator batching": no text discusses it |
| 17-18 | §6.4: reconciling 4.21, 3.234, 3.858 and 4.287 took me several passes |
| 23-24 | Appendix B: two registered sets, two baselines, two archives and corrected values. I could not state the conclusion without notes |

**Terms never explained for me:** XSK, XSKMAP, NAPI, softirq, SR-IOV, KNI (before page 13), TAP, C0 residency, skb, n-tuple rule, "guarded mbuf", "learning frames", "NEXT action", "interleaved" versus "separate" (Table 3).

**Tables and figures**

- Figures 1 and 3 are clear. Figure 2 is dense but useful. Figure 4 adds little to its text.
- Figure 5 is the best result figure. Its caption does not explain the crosses (only a label in the plot does), and there is no table with its values, although the abstract quotes a range from it.
- Figure 6 is clear.
- Figure 7 overplots too much at 128 and 1024 B to compare systems. It is also the only view of loss against load for the main comparison, and it is in an appendix.
- Table 2 is readable. Tables 3 and 4 need the text to be interpreted, because step-down artefacts are printed as data.
- Four of the six figures in the body are diagrams. For a SIGMETRICS paper I expected latency or loss curves there.

**What I would take to my own work.** (a) Compare throughput × delay with the buffer pool to detect a hidden backlog. (b) A loss-limited rate can measure the slow state of a bistable system. (c) Sweep intermediate sizes, not only the extremes. (d) For polling systems, cycles per operation counts cores. These are good lessons. None needs XPM.

## 7. Consistency checks

Recomputed from printed numbers and found correct: Table 9 percentages, 1.7-2.1× (6.891/3.234, 5.512/2.911, 5.512/3.234), 38% and 39% (2.811/2.040, 2.902/2.089), 1.9× cycles, 62% (1.56 against 4.14), Equation 3 (3.12, 2.08, 1.56 Mpps), pool/rate = 15.4 ms at 192 B, Table 13 means (10.8%, 29.2%), Table 6 payload rates.

The same configuration measured more than once (four-NF O2A chain, classifier, later kernel):

| Setting | Values (Mpps) | Explained? |
|---|---|---|
| 64 B, 19 Dec | 2.930 (T17), 2.805 (T4), 2.320 (§6.3.2) | No. The text only calls the last "low in this session" |
| 128 B, 19 Dec | 2.417 (T17), 2.953 (T4), 2.943 (§6.3.2) | No. "We have not explained this difference" (App. J) |
| 1518 B, 25 Dec | 2.624 (T2), 2.811 (T4) | Yes, a 10% step-down |
| Redirect, 64 B | 3.62, 1.76, 3.94 (T3) | Yes, one 5 s trial stopped the search |

The unexplained differences reach 18-21%. That exceeds the 5% transfer gains at 128 and 512 B and the gaps of 10-16% in Table 9. It does not reach the 38% gain at 1518 B.

Two further points need an answer:

1. **Kernel builds.** The same XPM chains lose about 20% between builds 138 and 149: 3.79-3.82 to 3.06-3.08 Mpps for the mixed chain, 4.21 to 3.234 for one ONVM NF, and 4.67 to 3.751 for one native NF (App. I and Table 9). The baselines do not: FLASH goes from 4.05 to 4.18, and ONVM over AF_XDP is about 4.0 before (derived from the 1.04-1.06× ratio) and 3.86-4.29 after. So the regression looks specific to XPM or its classifier.
2. **FLASH ordering.** Appendix I gives one native XPM NF at 4.67 Mpps at 64 B on 12-13 December. §6.4 gives one FLASH NF at 4.05 on the same dates and says only two XPM NFs were compared with it, at 3.95. Two native NFs in Fig. 9 are near 4.2, not 3.95. If placement differs, say so. If it does not, the FLASH order reversed as well.

## 8. Strengths

1. **Unusual honesty.** Failed predictions, adverse sessions, search artefacts and unexplained drops are all stated. I trust the numbers as reported.
2. **The driver copy-path study (§6.3.1).** It has a clear hypothesis, a flag intervention, a one-byte control, a second program (`xdpsock`), and a neat Little's-law check that finds the backlog.
3. **A useful warning about loss-limited rates.** At 256 B the standard metric reports a rate 2.6 times below what the path can do.
4. **Correct reading of the cycles metric.** The paper says that cycles per packet mostly count polling cores, and supports it with cycles per second.
5. **A precise ownership protocol** with stated invariants, a stated NF contract and a stated fault model.

## 9. Weaknesses, most important first

1. **The motivating scenario shows no benefit, and the case for XPM over an adapter is not tested (§1, §6.1, §6.2, Table 6).**
   - Scan-encrypt-monitor runs at the same rate with sharing and with copying. The adapters were not run on it.
   - The encryptor is example software AES that delivers 24 MB/s on a 100 GbE port, so it decides the outcome by itself. No NF cost between forwarding and 40 µs was measured.
   - §6.1 says XPM fits when native functions "must keep their own interface". But §2 says existing AF_XDP programs must be ported to XPM's interface. If they must be ported anyway, why not port them to mbufs and use half the CPU?

2. **Recovery is the only remaining advantage, and it has no baseline (§6.1, §6.6, Table 11).**
   - The adapter's behaviour after a kill is "established from its source". No adapter NF was killed.
   - The 92.6 ms gap is compared only with an earlier XPM build that slept for seconds. 84 ms of it is process start.
   - Packets lost, the split between SIGTERM and SIGKILL, loads near capacity and the native-to-ONVM direction are not reported.
   - XPM is worse in the other direction: a native NF crash stops the manager and both chains.

3. **The comparison with single-kind platforms cannot be interpreted (§6.4, Table 9).**
   - XPM runs its slow program and the baselines run a fast one. In the mixed chain the slow program alone costs 26% (4.14 to 3.06 Mpps), more than four of the six gaps in the table and close to the other two.
   - CPU and interrupt placement also differ from the mixed chain, FLASH is one session, and the ONVM order reversed.
   - Redirect-only XPM exists and was not run. This is the cheapest gap to close, and it affects an abstract sentence.

4. **Unexplained variation is as large as many of the effects (§6.4, Tables 3, 4, 17, App. J, K).**
   - About 20% is lost between two kernel builds, only for XPM, with no cause found. Yet the paper's central question is "what limits throughput".
   - The same chain on the same day differs by 18-21%.
   - The search turns one failed 5 s trial into a halved rate (1.76 against 3.62 Mpps), and a 10% step-down into an apparent gain. 3.234 appears three times in Table 9 and 4.287 twice, which suggests that the search grid sets the values.

5. **The performance model does not explain the main limit (§4, §6.3.2, §6.3.3, App. B).**
   - Equation 1 with measured low-load demands is wrong by 1.6-7.5×. At 90% load it gives 10.28 Mpps for a chain that delivers under 4.
   - The interrupt model has 10.8% and 29.2% error, no better than a constant (9.0% and 28.1%). The paper notes that the first ranking depends on which session feeds the constant.
   - Equation 3 was written after the data. Its copying term is checked at four points, which cover only two new sizes, and its constant (160 ns per line) is not explained.
   - The added-work test is mostly 1/(W + small), as the paper admits.

6. **"The kernel path sets the rate, not the shared buffers" is stated too strongly (§1, §6.3.2, §6.4, §9).** A four-NF ONVM chain over the same kernel interface saturates at 4.6 Mpps, 11% above XPM. The interrupt core (CPU 23) is on NUMA node 2, while the workers and, from App. I, the NIC are on node 3. The paper never discusses this for the core it calls the bottleneck. Giving the transmit interrupt its own core adds 41-52% at 64 B with the classifier, so the headline rate belongs to one placement.

7. **Coexistence with Linux is the stated reason to use AF_XDP, and the results are poor (§2, §6.5, Table 14).** An idle XPM cuts TCP to 63% on its queue and 80% on another. Under load TCP falls from 16.5 Gb/s to 42 Mb/s even on its own queue. Only overload was tested. Neither the abstract nor the conclusion mentions this.

8. **Presentation (all of §6).** Too many dates, builds and exceptions sit in the main argument, and numbers that the authors believe to be artefacts are still printed as results.

9. **External validity (§7).** One host, one NIC family, one queue per port, and unexplained host freezes on the kernel used for most results.

## 10. Questions for the authors

1. For which concrete, existing native function is porting to XPM's interface easier than porting to mbufs?
2. What happens to an adapter chain when its NF is killed? How many buffers leak, and does forwarding stop?
3. How many packets are lost per failure, and does recovery work at 90% of the loss-limited rate and in the native-to-ONVM direction?
4. What are Table 9's gaps with redirect-only XPM?
5. Does booting build 138 again restore the earlier rates? Do the baselines change?
6. Why is the interrupt core on a different NUMA node from the workers? What is the rate with a local one?
7. Why not use the split-interrupt layout, given its gain?
8. What did the validation builds count (§3.4)? Were there any illegal transitions?
9. How do the 4.67, 4.05 and 3.95 Mpps figures of 12-13 December fit together (§6.4, App. I)?
10. What does the generator-batching row in Table 8 imply? If waiting for 16 packets cuts loss from 0.700% to 0.016%, how much of every reported rate is a property of the generator?
11. Where and when were the predictions registered, and can a reader check that?

## 11. Fixes most likely to raise the score

1. **Sweep NF cost.** Use the added-work knob of §6.3.3 from 0 to about 2 µs with transfer, copying and the fused adapter, at 512 and 1518 B, plus an encryptor that uses hardware AES. This tests the 500 ns rule, gives operators a decision curve, and fixes the motivating case. (C1, C4, C5)
2. **Kill an adapter NF** and stock ONVM in the same 20-trial workload. Report packets lost and buffers leaked. Add near-capacity and A2O trials. (C1, C2, C3, C4)
3. **Rerun Table 9 with redirect-only XPM** in two sessions. (C4)
4. **Resolve the kernel-build regression** by going back to the older build with all systems. (C4, C5)
5. **Replace the step-down search** for headline comparisons with fixed offered-rate grids, repeated trials and intervals, or use saturated rates throughout. (C4, C6)
6. **Lead with the driver finding.** State the Little's-law test and the two operating points as the main insight, and sample the queue or lower the load within a trial to show whether the slow state is truly self-sustaining. (C5, C6)
7. **Cut the abstract to five numbers,** define session, campaign, survey and confirmation in one place, move dates out of the prose, and add 128 B and the classifier condition where they are missing. (C6)

## 12. Recommendation

Weak reject (2.9). The work is careful and honest, and the driver study deserves to be published. As a paper about XPM, it shows that the system works but not that anyone should choose it: its own example shows no gain, a simpler design matches it for half the CPU, and its remaining advantage is not compared. Most of the gaps can be closed with experiments the authors already have the tools to run, so I would support a resubmission rather than a flat rejection.

## 13. Scores in JSON

```json
{
  "rubric_version": "1.0",
  "paper_commit": "0fb73c51",
  "reviewer": "non-specialist SIGMETRICS reader",
  "wrote_any_part_of_paper": false,
  "confidence": 3,
  "scores": {"C1": 2.5, "C2": 3, "C3": 3.5, "C4": 3, "C5": 3, "C6": 2.5, "C7": 3},
  "evidence": {
    "C1": "Table 6 and section 6.2: the motivating scan-encrypt-monitor chain gains nothing over copying and was not run on the adapters; section 2: existing AF_XDP programs must be ported anyway",
    "C2": "Sections 1 and 8 credit shared UMEM, per-frame descriptors and home-pool return to CNDP; new are the ONVM binding and cross-runtime recovery (section 3.4) and the persistence of the known mlx5 copy path (section 6.3.1)",
    "C3": "Section 3.2 and Figure 3 give states and two invariants; section 6.6 gives 20 kill trials and 5,000 fixture attempts, but only at moderate load, 64 B and O2A; validation-build counts are not reported",
    "C4": "Tables 3 and 4 repeat the adapter and copying results; Table 9 uses unmatched XDP programs (disclosed); FLASH is one session; section 6.1 states that no adapter NF was killed; one host and one NIC",
    "C5": "Table 7 confirms the driver copy path by intervention and section 6.3.1 matches rate times delay to the pool; Equation 1 misses by 1.6-7.5x (section 6.3.3) and the interrupt model does not beat a constant (Appendix B)",
    "C6": "Tables 4 and 17 give 2.953 and 2.417 Mpps for the same chain and day, unexplained (Appendix J); the abstract holds about 20 numbers; sections 6.1-6.4 require tracking dates and kernel builds",
    "C7": "Appendices A, B, J and K report failed trials and failed predictions; section 5 describes only a planned artifact package"
  },
  "caps": [],
  "desk_failures": ["D5: section 5 lists the contents of a planned artifact but not where it will be released"]
}
```
