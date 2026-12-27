# Review: XPM: Zero-Copy Interoperability for Heterogeneous Network Function Chains

- Rubric version: 1.0
- Paper commit: eabc3bb4
- Reviewer: non-specialist SIGMETRICS reader (performance evaluation of storage and distributed systems; no hands-on use of AF_XDP, DPDK or OpenNetVM)
- Wrote any part of the paper: no
- Confidence: 2
- Basis: the PDF and its extracted text only. I did not open the data, scripts, repository, earlier reviews, or the web. I viewed rendered pages 1, 3, 4, 5, 7, 12, 15, 16 and 17 for the figures, and read the tables on the other pages as extracted text. I did not check any reference against its source.

## 1. Summary

XPM is a user-space manager that lets OpenNetVM processes and in-process "native" functions work on the same packet buffers while the NIC stays on its Linux driver, by giving each buffer a permanent DPDK header and an explicit owner. The paper specifies the ownership states and a crash-recovery procedure, and measures a four-stage forwarding chain against copying, two zero-copy OpenNetVM adapters, and reference forwarders on one host. XPM reaches about 3.8 to 4.0 Mpps at some frame sizes, is not reliably faster than the simpler fused adapter while using 1.9 times its cycles, gives no throughput gain over copying on the scan/encrypt/monitor workload that motivates it, and its interrupt model does not transfer across frame sizes.

## 2. What an outsider gets from the abstract and introduction

- **Problem:** clear. Two kinds of NF use different buffer formats, so chaining them needs copies or an ownership agreement.
- **Idea:** clear. One permanent DPDK header per frame plus an owner and a home pool.
- **Main result:** I could not state one. The second abstract paragraph has more than ten numbers. Some favour XPM (39-53%, 6-8%), some go against it (1.9x, 2.1x), and some are diagnostic (NIC loss, IRQ split, 92.6 ms). I do not know which one the authors want me to remember.
- **Wrong impression I formed:** I believed XPM could chain an existing AF_XDP program with an existing OpenNetVM program. Page 19 told me it cannot.

## 3. Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem and significance (15%) | 2.5 | The need is argued ("an operator may want", §1), not shown. On the motivating scan/encrypt/monitor chain, transfer and copy confirm 660.53 vs 664.00 kpps at 64 B and an identical 16.15 kpps at 1518 B (Table 5). The benefit appears in no-op forwarding (Table 1). |
| C2 Novelty (20%) | 2.5 | §8 credits CNDP with the shared UMEM, per-frame header and home-pool return. The authors' own ONVM adapter (§6.2) already gives a zero-copy mixed chain on a kernel-bound NIC. What is left is the permanent mbuf used across two runtimes and the audit and recovery protocol (§3.2, §3.4). |
| C3 Design and correctness (10%) | 3.0 | Clear state machine, two invariants, a boundary guard and a grace period (Figure 3, §3.2-3.4). 20 kill trials and a 5,000-attempt fixture (§6.7). Kills run at only 0.5-1.0 Mpps and only on ONVM NFs. |
| C4 Evaluation soundness (25%) | 2.5 | Several relevant baselines and very open disclosure, but the headline 3.75-4.00 Mpps comes from one of three sessions that span 1.76-3.94 Mpps at 64 B (Table 4), search rules differ between the systems compared in the abstract (§5, Table 7), and nominally equal configurations disagree widely (Table 8, §6.6). |
| C5 Modelling and insight (15%) | 3.0 | The driver copy path is identified, predicted in advance and confirmed by intervention (Table 9), and IRQ placement is a paired intervention. The model works only for imposed NF load. On five registered settings it has 29.2% error against 28.1% for a constant (§6.6, Appendix B). |
| C6 Presentation (10%) | 2.5 | Short, clean sentences and good Figures 1-3. No single message, key terms used before definition or never defined, results identified by calendar date, and unreconciled numbers (W3 below). |
| C7 Reproducibility and integrity (5%) | 3.0 | Negative results are reported unusually well (§6.2 replay, Table 12, host freezes in §7). The artifact is described as "planned" (§5), with no location. |

Weighted total: 0.375 + 0.50 + 0.30 + 0.625 + 0.45 + 0.25 + 0.15 = **2.65**.

## 4. Caps

**K3 applies (total cannot exceed 2.5).** Three abstract claims mislead without a condition that the body gives and the abstract omits. Any one could be fixed in a sentence.

1. **Size of the small-frame dip.** The abstract says that at 128 bytes a driver copy path "lowers this to 3.08 Mpps". Table 9 shows the same path lowering the confirmed rate to 2.04 Mpps at 192 B and 1.41 Mpps at 256 B. A reader of the abstract concludes that the worst case is about 20% below the headline. The paper's own worst case is about 65% below it.
2. **The adapter comparison.** The abstract says XPM confirms 6-8% higher rates at 1518 B "in three sessions". §6.2 reports a fourth comparison, the 20 December replay, in which the adapter passes five of five 1518-byte trials at XPM's own earlier rate and XPM passes three of five. The text says this "favors the adapter". The abstract also omits that the order reverses at the other three sizes (Table 4).
3. **What "both kinds" means.** The abstract defines the second kind as NFs that "use AF_XDP, a Linux socket type", then says XPM "runs both kinds in one chain". §7 says standalone AF_XDP applications fall outside the interface. The native NFs measured are in-process functions called with XPM's own holder (§3.6). The abstract gives the matching condition for OpenNetVM ("compatible", "rebuilt") but none for AF_XDP.

I considered K2 and rejected it. The numbers I could check are correct, and the body discloses every contrary result above.
K4 does not apply: the fused adapter and kernel-bypass OpenNetVM are both present.
K5 does not apply: no criterion is at 2.0 or lower.

**Total: 2.5 (weak reject).**

## 5. Desk checks

| Check | Result |
|---|---|
| D1 page limit | **Unresolved.** The body ends on page 20 and references fill pages 21-22. Appendices A-D add three pages (23-25) that the main text relies on. If appendices count as technical content, the paper is at 23 pages. Check the call before submission. |
| D2 anonymity | No names or links seen. Build identifiers (99941851, b5671b3, 43ab24b) look like commit hashes and could identify a public repository. |
| D3 AI disclosure | Pass (§5, "Use of generative AI"). |
| D4 references | Not checked against sources. |
| D5 release declaration | Incomplete in the PDF. §5 says what the package will contain and calls it planned. It does not say where it will be. |
| D6, D7 | Cannot be checked from the PDF. |

I list no confirmed failures in the JSON. D1 and D5 need an answer before submission.

## 6. Strengths

1. **Honest reporting.** The paper prints a session it loses by 51% (Table 4), a replay that favours the baseline (§6.2), a model that a constant beats (Appendix B), and a reference 2.1 times faster than itself (§6.4). Few submissions do this.
2. **The driver copy path result** (§6.6, Table 9). A surprising effect is explained by a mechanism, six outcomes are registered before the change, one byte or one flag removes it, and a second program shows it. This is the best piece of performance analysis in the paper.
3. **A clean ownership specification.** Figure 3, the four transitions in §3.2 and the two invariants are understandable without DPDK experience.
4. **A useful measurement lesson.** Per-packet demand of busy-polling stages falls from 634 to 97 ns between 10% and 90% load, so low-load demands underestimate capacity by 1.6 to 7.5 times (§6.6).
5. **A same-build copy control** (§6.1), which isolates the handoff from the rest of the system.

## 7. Weaknesses, most important first

**W1. The motivating scenario shows no throughput benefit, and the alternative was not run on it.**
§1 motivates XPM with a scanner and encryptor feeding a monitor. On that chain, transfer equals copy (Table 5) and per-packet cycles differ by at most 0.3% (Table 6). At 1518 B the confirmed load is 21.53 kpps, about 0.26 Gb/s on a 100 Gb/s port, where a copy cannot matter. The remaining gains are a median 4.5% fewer cache misses and 3% lower p99 at 64 B, and at 1518 B both ranges span zero. Table 5 has no adapter row, so the paper never shows XPM against its real competitor on its own use case.
The second part of the scenario, that the host "can still serve selected traffic", is also not supported. Idle XPM costs TCP 37% of its goodput, and under load TCP falls from 16,465 to 0.18 Mbps on the shared queue (Table 13). That load is above XPM's own limit (9.83% loss alone), so the useful question, coexistence below saturation, is not answered.

**W2. The simpler alternative appears to be enough.**
The fused adapter runs the same four stages with zero copies on a kernel-bound NIC, at rates the paper calls similar to session variation except at 128 B (§6.2), for about half the cycles. The paper then says it does "not claim a general throughput advantage". I looked for the reason to choose XPM and found two candidates: choice of XDP program, and crash recovery. Neither is demonstrated against the adapter. The classifier is slower than both adapters at 64, 1024 and 1518 B (Table 3), and what the adapter does after an NF crash is not measured.
A native NF here is an in-process function given an address and a length, and the adapter shows that such a function runs directly over mbufs. The two-runtime problem therefore looks partly created by the design.

**W3. Numbers for what looks like the same configuration disagree, often without explanation.**

| Configuration as I understand it | Values | Where |
|---|---|---|
| Four-NF O2A, 64 B, shared IRQ on CPU 23 | 1.76, 3.62, 3.94 Mpps, and 2.320 as the IRQ control | Table 4, §6.6 |
| Same, 1024 B | 3.44, 3.58, 3.75, and 2.943 as the IRQ control | Table 4, §6.6 |
| O2A, 128 B, 3.20 Mpps offered, CPU 23 | 0.002% loss and 5.320% loss | Table 8, rows 1 and 4 |
| O2A, 128 B, 3.50 Mpps offered, CPU 23 | 2.412%, 0.700% and 13.378% loss | Table 8, rows 2, 3 and 5 |
| O2A redirect-only, 128 B, PDR | 3.08 and 2.89 Mpps | Tables 3 and 9 |
| One native NF, 64 B | 3.96 and 4.67 Mpps | §6.4 and §6.5 |
| One ONVM NF, 64 B, on XPM | 4.21 and 3.234 Mpps | §6.4 (disclosed, cause unknown) |
| 25 December, one ONVM NF vs four mixed NFs, 64 B | 3.234 vs 3.935 Mpps, so the shorter chain is slower | §6.4, Table 3 |

"Each intervention has its own control" (Table 8 caption) does not explain a factor of over 2,000 in loss at the same rate. The XDP program used in the IRQ follow-up is not stated.
This matters for an abstract claim. Splitting the interrupts raises the rate against its own control, but at 128 and 1024 B the improved rates (3.072 and 3.572) are no higher than the default shared layout reaches on 25 December (3.078 and 3.754). At 64 B the gain is 84% against the control and 8% against Table 3. I cannot tell whether splitting helps or whether the controls were degraded.

**W4. The headline rates are the good session, found with uneven search rules.**
- 3.75-4.00 Mpps is the 25 December session. The abstract does not give the between-session range in Table 4. Only the 64-byte value of 19 December is explained by the search.
- On that day a group that passed only three or four of five trials could be repeated once. The 64-byte value (3.935) needed the repeat (†).
- The 3.76 Mpps xdpsock value comes from a coarser search with no repeats. Its limit lies somewhere between 3.835 and 4.290 Mpps, a 12% gap. The abstract compares it with XPM values at 64 and 1024 B found by 1% bisection. §5 promises equal rules within a comparison.
- Figure 5 shows losses from 0 to about 1% at nearly the same offered rate, especially at 1024 B. A pass/fail threshold on such data is fragile. The replicate is the session, and there are two or three. No confidence interval or loss-probability curve is given.
- Everything apart from copying and adapters is one session, on one host and one NIC family (disclosed in §7).

**W5. No single message, and the modelling adds little to the design.**
Interoperability, recovery, a measurement study and a model compete for the reader, and the seven evaluation subsections do not build to one conclusion. The model is the utilization law. It misses by 1.6-7.5 times with low-load inputs, loses to a constant on both registered sets (10.8% vs 9.0%, and 29.2% vs 28.1%), and then is "only" used for placement at a fixed frame size. The successful part (Figure 7) predicts that a core busy for W+33 ns per packet delivers 1/(W+33 ns). In the 1024-byte held-out test, the 250 ns prediction is just the calibrated baseline, so one point tests the model. The keyword "performance modeling" and the title of §4 promise more than this.

**W6. Recovery is narrower than the abstract suggests.**
Only ONVM NFs are killed, at 0.5-1.0 Mpps, 64 B, stateless. Native NFs run inside the manager, so a native crash is presumably a manager crash, which §6.7 puts outside the fault model. The paper should say this plainly. The frame audit runs at shutdown, so it checks the end state and not the recovery step itself. §3.4 describes validation builds that count illegal transitions, but I found no reported result from them. The improvement from 2.073 s to 92.6 ms is mainly the removal of one-second sleeps.

**W7. The cycles-per-packet metric mostly counts pinned pollers.**
At a fixed offered rate, busy-polling cores burn the same cycles whatever they do. 21.4k, 16.5k and 11.4k cycles at 1.312 Mpps correspond to roughly nine, seven and five cores at about 3 GHz. Reporting the core count would be clearer, and useful work per packet would say more about real cost.

## 8. Where I got lost

- **p. 1, lines 37-43.** "PMD", "mbuf", "SR-IOV" and "transmit descriptors" appear with no definition. "mbuf" is central and never defined. PMD is never expanded as an acronym.
- **p. 1 (abstract) and p. 2.** "Same-build copying" and "fused adapter" are used in the abstract and introduction and defined on pages 10 and 11.
- **p. 2.** NAPI, softirq, XSKMAP and the fill ring arrive in one paragraph. A small figure of an AF_XDP socket and its four rings would fix this.
- **p. 3.** In Figure 1 the A2O and O2A labels appear before the text defines them. "Guarded" is used before the boundary guard is described on page 5.
- **pp. 7-8.** PDR is used throughout §4 and defined only on page 9, as "partial drop rate", although it is used as a throughput.
- **p. 9.** Two search procedures with dates, thresholds and exceptions. I could not keep track of which table used which. A table would help.
- **pp. 11-12.** Results are named by date (17-18, 19, 20, 24, 25 December), and "campaign", "session", "acquisition" and "cohort" seem to mean overlapping things.
- **p. 13.** The TCP paragraph gives loss at an overloaded point first. I needed Appendix C to follow it.
- **p. 14.** Six reference systems, each with its own caveats, and no summary of what they mean for XPM.
- **pp. 15-18.** §6.6 moves between two native NFs, the four-stage mixed chain, "archived" and "registered" data and four interventions. This is where I lost the thread.
- **p. 16.** Figure 7 joins computed points, so H3 bends at 200 ns although the text puts the knee at 221 ns.
- **p. 18.** Table 8 lists a batching effect (0.700% to 0.016%) that the text then says did not repeat (13.34-13.61% for all group sizes).

Figures 1-3 are clear. Figure 5 is overplotted near the threshold, where the comparison is decided. Figure 6 is readable, but its three-NF mixed dip at 1024 B (14%) is not explained. Table 3 mixes rates and cycles in one body. Tables 1, 2, 5 and 9 are easy to follow.

## 9. Numbers rechecked from the PDF

I had only the PDF, so these check arithmetic and consistency, not raw data.

| Claim | Recomputed | Result |
|---|---|---|
| Transfer 39-53% above copy, 1518 B | 2.902/2.089 = +38.9%, 2.811/1.836 = +53.1% | Agrees |
| XPM 6-8% above faster adapter, 1518 B | +6.1%, +7.6%, +7.8% from rounded rates | Agrees |
| 1.9x cycles vs fused | 21.4/11.4 = 1.88 | Agrees |
| Kernel bypass 2.1x and 1.9x | 6.891/3.234 = 2.13, 5.512/2.911 = 1.89 | Agrees |
| Model error 29.2% and 10.8% | 29.4% and 10.7% from rounded Table 12 values | Agrees within rounding |
| Shared and split IRQ predictions | 0.88/365 ns = 2.41, 0.88/215 ns = 4.09 Mpps | Agrees |
| NF knee at 221 ns | 1/3.93 Mpps - 33 ns = 221 ns | Agrees |

## 10. Questions for the authors

1. Which XDP program did the IRQ follow-up use, and why is its shared-layout rate 2.320 Mpps at 64 B when the same layout gives 3.62 and 3.94 elsewhere?
2. Why is a one-NF ONVM chain slower than the four-NF mixed chain on 25 December?
3. How does the fused adapter perform on scan/encrypt/monitor, and what happens to its frames when an NF is killed?
4. What would an owner of an existing AF_XDP program have to change to run it in XPM?
5. What are the XPM, adapter and xdpsock confirmed rates at 192 and 256 B?
6. What does TCP retain when XPM runs at 50% and 80% of its own limit?
7. What happens when a native NF crashes?
8. Did the validation builds report any illegal transitions, and under what load?

## 11. What I would take away

- Measure the per-packet cost of polling stages near saturation, never at low load.
- A driver optimisation can switch on with queue depth and cut throughput sharply for one range of sizes. Test sizes between the usual ones.
- A 0.1% loss threshold can move by tens of percent between sessions. Repeat sessions, not only trials.

I would not take away a reason to adopt XPM over the fused adapter.

## 12. Fixes most likely to raise the score

1. **Abstract (removes K3).** State the 192- and 256-byte rates, state that the adapter order varies between sessions and sizes, and say that native NFs are in-process functions written to XPM's interface.
2. **Run the adapter on the scan/encrypt/monitor chain and in the kill test.** If XPM isolates or recovers where the adapter does not, make that the main message (C1, C2).
3. **Find a realistic chain where transfer beats copying**, with NFs light enough that memory traffic matters, or narrow the motivation (C1).
4. **Reconcile the numbers.** One table with every O2A configuration, its XDP program, IRQ layout, kernel, search rule and rate, and an explanation of the Table 8 controls (C4, C6).
5. **Repeat xdpsock and XPM interleaved under one search rule**, and report the range over sessions in the abstract (C4).
6. **Add a driver-copy term to the model** and test it on new sizes, or shorten §4 and lead with the copy-path finding (C5).
7. **Define mbuf, PMD, UMEM, PDR and the two adapters before first use**, and replace dates with named experiments (C6).
