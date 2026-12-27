# Review: XPM: Zero-Copy Interoperability for Heterogeneous Network Function Chains

- **Reviewer role:** non-specialist SIGMETRICS reader. My field is performance evaluation of storage and distributed systems. I know AF_XDP, DPDK and OpenNetVM only by name.
- **Paper version:** 3a27f267. Rubric 1.0.
- **Involvement:** I wrote no part of this paper.
- **Basis:** the PDF only. I opened no data files, repository, earlier reviews or web pages. I did not recompute results from raw data. I checked the arithmetic between printed tables and text, and I did not check that references are real.
- **Confidence:** 2 of 5.

## 1. Summary

XPM is a manager process that lets OpenNetVM network functions (separate DPDK processes) and functions written to XPM's own in-process interface work on the same AF_XDP packet buffers. It does so by giving each buffer one permanent DPDK descriptor and one home pool, by passing ownership between the two sides, and by sweeping up the buffers of an OpenNetVM function that dies. The evaluation, on one host and one NIC family, finds that the mixed chain saturates at about 4.14 Mpps, that the NIC driver silently copies frames of up to 256 B under backlog and can lose up to 62% of capacity, that avoiding a copy helps only for large frames with trivial functions, and that a simpler adapter reaches comparable rates with about half the CPU.

## 2. Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem and significance | 2.5 | The need is asserted ("an operator may want", §1) with no evidence of demand. On the paper's own motivating chain, ownership transfer gives no capacity gain (Table 6) and the adapters were not run (§6.2). The recovery benefit is exercised on that chain (§6.6), so the case is not empty |
| C2 Novelty | 3.0 | Shared UMEM, per-frame headers and home pools exist in CNDP (§1, §8). The new part is permanent mbufs usable by OpenNetVM processes plus recovery across both runtimes. The paper says "The same protocol could be added to an adapter" (§6.1). The persistent driver copy state (§6.3.1) is a small finding of its own |
| C3 Design and correctness | 3.5 | Explicit ownership states and invariants (§3.2, Fig. 3), 20 hardware kill trials, 5,000 randomized local trials (§6.6). No proof or exhaustive check. Kills happen at 0.5 and 1.0 Mpps with 64 B frames only, and the audit runs at shutdown |
| C4 Evaluation soundness | 2.5 | Two headline comparisons rest on unmatched or unstable data. The single-kind gap uses different XDP programs and reversed order between campaigns (Table 9, §6.4). The adapter result ranges from -51% to +37% across sessions (Table 3). An unexplained drop of 20-29% between campaigns is larger than most claimed effects. All of this is disclosed, and the driver-copy and 1518 B transfer results are solid |
| C5 Modelling and insight | 3.0 | One main effect is explained by intervention (Table 7). Equation 3 was fitted afterwards and only 4 of 13 checks test the copying term. The interrupt model loses to a constant (Table 13). The knee model holds out well, but for imposed work only (§6.3.3) |
| C6 Presentation | 3.0 | Problem and idea are clear from the introduction, and Table 1 helps. A non-expert loses the thread in §6.1, §6.3.2 and §6.4, where results are organised by calendar date and rates for one configuration keep changing |
| C7 Reproducibility and integrity | 3.0 | Failures and unfavourable results are reported unusually openly (§6.4, Appendix A, Table 13). The artifact is only "planned" (§5) and no location is given |

Weighted total before rounding: 2.85.

## 3. Caps

None. I considered these:

- **K2 (false headline or hidden contradiction):** no. The contradictions I found are reported in the paper.
- **K3 (materially misleading without an omitted condition):** no, but the abstract's "similar loss-limited rates" is the closest case. The sessions disagree by far more than "similar" suggests. The body says so, and the wording does not favour the authors. The 4.14 Mpps claim also omits "one queue per port, both interrupts on one core". That omission works against the authors.
- **K4 (missing strongest baseline undisclosed):** no. The missing mixed chain over the kernel-bypass driver is disclosed, with the admission that it "could outperform every mixed chain we measured" (§6.4).
- **K5:** no. No criterion is at 2.0 or lower.

## 4. Desk checks

| Check | Result |
|---|---|
| D1 Length | The body ends on page 20 and references fill pages 21-22. Appendices A-I take five more pages. Passes only if the call exempts appendices. Authors must confirm |
| D2 Anonymity | Pass on the PDF. A private build hash (99941851, Appendix A) should be removed if any public repository contains it |
| D3 AI disclosure | Pass (§5, "Use of generative AI") |
| D4 References | Not checked (no web access) |
| D5 Artifact declaration | The content is listed, the location is not (§5). Appendix H speaks of "the artifact" as if it exists. Not decidable from the PDF |
| D6, D7 | Not decidable from the PDF |

## 5. Reading as an outsider

### After the abstract and introduction only

- **Problem:** yes, I can state it. Two packet frameworks use different buffer descriptors, so a chain that uses both must copy or must agree on who owns each buffer.
- **Idea:** yes. One permanent descriptor and one home pool per buffer, and ownership moves instead of bytes.
- **Main result:** only partly. I get four findings and the statement that XPM "is not a faster way to forward packets". I cannot say in one sentence what a SIGMETRICS reader should remember. The abstract has about 15 numbers in its second half.

### One message?

No. There are three papers here: an interoperability system, a measurement of a driver slow state, and a comparison of frameworks. The driver slow state is the most interesting to me and has little to do with sharing buffers between two runtimes. The paper itself notes that a forwarder with no functions shows it too.

### Undefined or late terms

- **Abstract:** "redirect-only XDP program", "slower XDP program", "mlx5", "loss-limited rate". The two XDP programs are first explained on page 7 and in Table 1 on page 10.
- **Page 2:** "holder", "classifier program", and "confirm" as a technical verb. "Confirm" is explained on page 9.
- **Page 3:** "NAPI poller", "softirq", "IRQ affinity", "XSKMAP". The interrupt terms are central to §6.3.2 and never explained.
- **Page 4:** "EAL", "memzone". Figure 2 uses "CQ" without a key.
- **Page 9:** "censored" points, and "audit".
- **Page 10:** "repaired PMD". The reader learns that a patch exists but not what stock behaviour looks like without it.

### Where I got lost

- **Page 7, §3.4.** The owner-tag, parking and deferred-drop paragraph carries at least five failure windows in running text. A table of "NF dies here, buffer found by this" would fix it.
- **Page 8, §4.** "The two calibrated hypotheses" are mentioned before H1, H2 and H3 are named (page 16).
- **Page 11, §6.1.** Three sessions, a replay and a recheck give different winners. I had to build my own table to reach "inconclusive".
- **Page 11, Table 2.** At 128 B the loss-limited rate of redirect XPM (3.078) is higher than its overloaded rate (3.04). The reason, a slow state under overload, comes three pages later.
- **Page 12, Table 4.** The 25 December column shows a gain of 53% at 1518 B. The text and abstract say 38%. The explanation is in the text and not in the table.
- **Page 15, Table 8.** The control loses 0.7%, 2.4% and 13.4% at the same 3.50 Mpps. The caption warns me, but I no longer know what the system's normal state is.
- **Page 17, Tables 9 and 10.** The same values recur: 4.287 for both FLASH and OpenNetVM, 3.234 in three XPM cells, 3.758 at three xdpsock sizes. I believe this is the search grid. Three decimals hide a step of 5-10%, and no caption says so.
- **Page 23, Appendix B.** Demands are defined, found to be defined wrongly, and corrected after the outcomes were seen. It is honest but hard to follow.

### Figures and tables

- **Clear:** Fig. 1, Fig. 2, Fig. 5, Fig. 7, Tables 1, 6, 7 and 11.
- **Fig. 5** is the best figure in the paper.
- **Fig. 6** is all from the old kernel, with the classifier. It is used to support a claim about the redirect program on the new kernel.
- **Fig. 8** is from the old kernel too. Its one-NF native rate (4.67) disagrees with Table 9 (3.751).
- **Missing:** a table with the overloaded rates of all systems, since the abstract uses them.

### Do numbers for the same configuration agree?

| Configuration | Values in the paper (Mpps) | Explained? |
|---|---|---|
| Mixed O2A, classifier, 1518 B | 3.69 (16 Dec, §6.2), 2.902 (19 Dec) and 2.811 (25 Dec, Table 4), 2.624 (25 Dec, Table 2), passes at 2.867 (24 Dec, Table 12) | No. The drop from 3.69 is "not explained". The 7% gap between Tables 2 and 4 on one day is not discussed |
| Mixed O2A, classifier, 64 B, shared interrupts | about 3.6 confirmed in Fig. 6 (12-13 Dec), then 2.320, 2.805, 2.940, 3.011 | Partly |
| One OpenNetVM NF on XPM, 64 B | 4.21, then 3.234 | No |
| One native NF on XPM, 64 B | 4.67 (Fig. 8), then 3.751 (Table 9) | "Predates the kernel update" only |
| OpenNetVM-only on XPM, 64 B, 4.234 offered | Confirmed 15 Dec. Loses 20% on 24 Dec (Table 12) | No |
| Mixed O2A, redirect, 64 B | 3.62, 1.76, 3.94 (Table 3) | One failed 5 s trial stopped the search |
| Mixed O2A, redirect, 128 B | 3.20, 2.19, 3.08 (Table 3), 2.89 (Table 7) | Driver copying, in part |
| Overloaded mixed classifier chain | about 3.8 in Fig. 6 (my reading), 3.06 in Fig. 5 | Not mentioned |

So XPM lost roughly a fifth to a quarter of its throughput between campaigns, while the OpenNetVM baseline did not lose as much (inferred from the reversed ratios in §6.4). The paper changed kernels between them. Booting the old kernel again would separate the kernel from everything else, and the paper does not report doing it.

### Does the evaluation support the motivating scenario?

Weakly. The motivating chain is an existing scanner and encryptor that feed a native monitor. On that chain:

- Transfer and copying give the same rate (Table 6), so a plain copy would do.
- The adapter was not run, so I cannot tell whether the second runtime is worth having.
- The encryptor uses software AES and carries 23.8 MB/s of payload (0.19 Gb/s) on a 100 GbE card. A modern encryptor would sit somewhere between the two extremes that were measured. The paper says it did not measure that region.
- The "native AF_XDP" monitor is a thread of the manager, written to XPM's interface. Existing AF_XDP programs must be ported (§2). That weakens "without rewriting".
- What remains is recovery of a killed NF. This was tested here, but the adapter's failure behaviour was read from source and not tested.

### What I would take away for my own work

- A path advertised as zero-copy can hide a copying state, and testing only the smallest and largest sizes misses it.
- A loss-limited rate measures the slow state when load sustains that state. Report the overloaded rate as well.
- Cycles per packet on polling systems mostly count cores.

These lessons (§7) are useful and deserve more of the paper.

## 6. The abstract, sentence by sentence

| # | Sentence | Clear? | Supported by the body? |
|---|---|---|---|
| 1 | Operators may want to combine two kinds | Yes | Asserted only, no evidence of demand |
| 2 | OpenNetVM runs each NF as a process | Yes | Yes (§2) |
| 3 | AF_XDP is a Linux socket type | Yes | Yes (§2) |
| 4 | A mixed chain must copy or track ownership | Yes | Yes (§1-3) |
| 5 | XPM lets compatible NFs share buffers with native ones | Mostly. "Compatible" and "in-process interface" hide real limits | Yes (§3.2, §2). Existing AF_XDP programs do not qualify |
| 6 | Permanent descriptor, home pool, ownership, reclaim | Yes | Yes (§3). The body says recovery is "best-effort" |
| 7 | We measure what sharing costs and what limits it | Yes | Partly. The latency cost of the second runtime is not reported |
| 8 | 4.14 Mpps under overload | "Redirect-only XDP program" is undefined | Yes (Table 2, Fig. 5). Omits one queue per port and one shared interrupt core. §6.3.2 shows that a separate core raises the classifier rate by 41-52% at 64 B |
| 9 | Forwarder 4.23-4.29, OpenNetVM chain 4.6 | Yes | Only by two sentences in §6.4. No table, trial count or frame size for the 4.6 figure |
| 10 | From 128 to 256 B the driver copies | "mlx5" is undefined | Yes (§6.3.1, Table 7) |
| 11 | Copying persists, removes up to 62%, disabling restores the rate | Yes | Mostly. 62% is for 256 B. Persistence is inferred from whole-trial totals. The loss-limited rate returns to 3.31 at 256 B, against 4.00 at 1518 B |
| 12 | A simple model matches the size of the loss | Yes, and honest about the order | Yes, on few points (see W3) |
| 13 | Transfer carries 38-39% more 1518 B packets, none with encryption | Yes | Yes (Tables 4 and 6). At 64 B transfer is equal or 6% behind |
| 14 | Similar loss-limited rates to the adapter, 1.9x the cycles | Mostly | The 1.9x is supported at one size and load, and is 1.4-1.7x at each system's own rate. "Similar" is weakly supported: Table 3 spans -51% to +37%. "Inconclusive" would be accurate |
| 15 | 10-29% slower on single-kind chains, earlier campaign opposite | I do not know what to conclude | Yes as a report of Table 9. Programs are unmatched and the reversal is unexplained |
| 16 | 20 kill trials, every buffer accounted for, 92.6 ms | Yes | Yes (§6.6, Table 11). "Under load" means 0.5 or 1.0 Mpps at 64 B, about 57% and one third of the confirmed rates. The accounting is checked at shutdown |

I call no sentence false or misleading. Sentence 14 ("similar") is the weakest, and sentence 15 has no usable conclusion.

## 7. Strengths

1. **The driver-copy result.** A clean intervention (flag on and off, 256 against 257 B, Table 7) turns a puzzling dip into a cause. The effect also appears in a forwarder that is not the authors' system.
2. **Integrity.** The paper reports a reversed ranking, a failed registered model, failed confirmation trials, and a bypass driver that is twice as fast.
3. **A precise ownership design.** States, transitions, invariants and the NF contract are stated clearly enough for an outsider (§3.2).
4. **The negative result on copying.** Table 6 shows plainly when zero copy does not matter.
5. **Table 1**, which maps each experiment to program, kernel and date.

## 8. Weaknesses, most important first

**W1. The performance base is unstable and the cause is unknown (§6.2, §6.4, Tables 3, 9 and 12).** The same chain falls from 3.69 to 2.62-2.90 Mpps at 1518 B, and a one-NF chain from 4.21 to 3.234. XPM goes from 3-6% ahead of OpenNetVM to 16-29% behind. These shifts exceed almost every effect claimed except driver copying and the 1518 B copy. Appendix A compares two XPM builds on the new kernel only, so it rules out the later code changes but does not test the kernel. Results from both kernels are then combined into one argument (Table 1).

**W2. The motivating scenario shows no performance reason for XPM (§6.2, Table 6).** Copying is as good, the adapter was not run, and at 1518 B the encryptor is about two orders of magnitude slower than the forwarding path. The remaining argument is recovery, which was never compared with an adapter in an experiment (§6.1) and which the authors say an adapter could gain.

**W3. The copying model has a parameter that does not mean what it is called (§4, §6.3.1, Eq. 3).** The fit gives 160 ns per 64-byte line, or 0.4 GB/s. The paper's own copying crossing moves 24 lines per packet at 2.09 Mpps (Table 4), which is at most 20 ns per line for the whole stage. So the constant is not the time of a memory copy. The paper also argues that a shared core would give different rates for the two programs, and they are equal. Yet §2 says TX is serviced on the interrupt core, and §6.3.2 says one core serves both interrupts. The authors admit that they "have not identified which resource copying saturates". Equation 3 is therefore a one-parameter description, while §4 presents it as an extension of a CPU-demand law. Of the four points that test it, one is the calibration size with the other program, so only two new sizes are tested.

**W4. The first finding, "the kernel path sets the rate, not the shared buffers", is not established (§1, §6.3.2, §6.4).**
   - The loss evidence (Fig. 6) comes from the old kernel and the classifier. The claim is about the redirect program on the new kernel. In a later set the counter ratio falls to 0.17.
   - The OpenNetVM chain has the same number of NFs and also runs over AF_XDP, yet delivers 4.6 Mpps, 11% more. Something other than the kernel path as such is involved.
   - Moving one interrupt raises the classifier rate by 41-52% at 64 B. The limit is then a placement choice, and all other mixed-chain results keep the slower placement.

**W5. The comparisons are not matched where it matters (Tables 2, 3 and 9).** The single-kind comparison gives XPM the slower XDP program, and the paper says "We have not run redirect-only XPM on these chains." The program alone costs 26% on mixed chains, about the size of the whole gap. In the adapter comparison XPM polls about twice the cores, so equal throughput is not an equal-resource result. Throughput per core, or a second queue for the adapter, would answer that.

**W6. The latency cost of the second runtime is missing.** The paper asks "what the second runtime costs", but gives no latency for XPM against the adapters. The numbers it does give are worrying: the four-stage mixed chain has a p99 of 158 µs at 1.2 Mpps (Table 5), and the four-NF native chain 45 µs at half of its higher rate (§6.4). The factor of 3.5 is not discussed.

**W7. Recovery is tested gently (§6.6).** Loads are about one third and 57% of the confirmed rates, at 64 B only. The paper does not say how many buffers each victim held or how many the sweep found, so I cannot tell whether the hard cases occurred. There is no hardware run with the sweep turned off to show that buffers would leak. Packets lost during the gap are not reported.

**W8. Uncertainty is hard to judge.** The search moves in steps of 5-10%, and rules differ between campaigns and between systems in one table (Appendix H). Overloaded cells in Table 2 rest on two 5-second trials from one session, yet support "5-8% more". Model errors use the predicted rate as the base in §6.3.3 and the measured rate in Table 13. With the measured base, the 40.2% error of H1 becomes 67%.

**W9. Persistence is not demonstrated directly (§6.3.1).** The comparison with metastable failure needs a run that raises and then lowers the load. The authors say that they did not do this.

## 9. Questions for the authors

1. What happens to Tables 4 and 9 if you boot Linux 6.8.0-138 again with today's build?
2. What rate does redirect-only XPM reach on the chains of Table 9?
3. What are the rate, latency and CPU use of the fused adapter on the scan, encrypt and monitor chain?
4. What happens to buffers when you kill an NF in the adapter configuration?
5. What takes 160 ns per cache line? Is it the CPU, the send queue, or the NIC? What does a profile of the interrupt core show in the copying state?
6. If you raise the load at 256 B and then return to 2.0 Mpps, does copying continue?
7. How many buffers did the sweep reclaim in each of the 20 trials?
8. Why is the p99 of the mixed chain 3.5 times that of the native chain?
9. Why do all mixed-chain comparisons use the shared interrupt layout when a separate core is up to 52% faster?
10. Who runs OpenNetVM functions today and wants to write new ones against XPM's interface?

## 10. Fixes most likely to raise the score

1. **Return to the old kernel** for one session with the current build, and either explain the drop or restrict every claim to one kernel (C4).
2. **Run redirect-only XPM on the single-kind chains** (C4). It is one missing column in Table 9.
3. **Run both adapters on the motivating chain, kill an adapter NF, and use a realistic encryptor** or a sweep of NF cost between forwarding and encryption (C1, C2).
4. **Identify the resource behind the 160 ns,** and test persistence by lowering the load within a run (C5). Predict a second NIC driver, or new sizes, before measuring.
5. **Report latency and throughput per core** for XPM and the adapters (C4).
6. **Choose one message** (C6). I would lead with the driver slow state and the rule for when zero copy pays, and use XPM as the vehicle. Replace dates with named configurations, state the search step in each caption, and add one table of overloaded rates.
7. **Release the artifact** at an anonymous location (C7).

## 11. Rubric section 8 checks

| Check | Result |
|---|---|
| 1 Data against text | Not done, PDF only |
| 2 Same configuration agrees | Fails in several places (table in section 5) |
| 3 Controls | Table 8 controls differ by 19 times at 3.50 Mpps (0.700% and 13.378%). Disclosed |
| 4 Equal search effort | Not equal at 1518 B (0.5% against 2.9% brackets). Disclosed in §6.1 |
| 5 Missing abstract conditions | One queue and one interrupt core (sentence 8), session spread (14), load of the kill trials (16) |
| 6 Premise against vendor documents | Not done. The paper concedes that the bypass driver can share the NIC with Linux (§2) |
| 7 Divide out polling cores | Done by the paper: 28.0-28.3 against 14.9-15.2 billion cycles per second. The 1.9x counts cores |

## 12. JSON

```json
{
  "rubric_version": "1.0",
  "paper_commit": "3a27f267",
  "reviewer": "non-specialist SIGMETRICS reader",
  "wrote_any_part_of_paper": false,
  "confidence": 2,
  "scores": {"C1": 2.5, "C2": 3, "C3": 3.5, "C4": 2.5, "C5": 3, "C6": 3, "C7": 3},
  "evidence": {
    "C1": "Section 1 asserts the need without evidence; on the motivating scan/encrypt/monitor chain transfer gives no capacity gain (Table 6) and the adapters were not run (Section 6.2); recovery is exercised on that chain (Section 6.6)",
    "C2": "Sections 1 and 8: shared UMEM, per-frame headers and home pools exist in CNDP; new are permanent mbufs for OpenNetVM processes and recovery across runtimes, which Section 6.1 says an adapter could also gain; driver copy finding in Section 6.3.1",
    "C3": "Section 3.2 and Figure 3 give states and invariants; Section 6.6 has 20 hardware kill trials at 0.5-1.0 Mpps and 64 B plus 5,000 local randomized trials; no proof, audit at shutdown only",
    "C4": "Table 9 compares unmatched XDP programs and the order reversed between campaigns (Section 6.4); Table 3 spans -51% to +37%; unexplained drop of the same chain from 3.69 to 2.62-2.90 Mpps (Section 6.2); all disclosed",
    "C5": "Table 7 confirms the driver copy cause by intervention; Equation 3 is post hoc with 4 of 13 points testing the copying term and an unidentified resource (Section 6.3.1); the interrupt model loses to a constant (Table 13); the knee model holds for imposed work only (Section 6.3.3)",
    "C6": "Problem and idea are clear from Section 1, but XDP programs, confirm, holder and interrupt terms are undefined at first use, and Sections 6.1, 6.3.2 and 6.4 are organised by date with changing rates for one configuration",
    "C7": "Section 5 only plans an artifact and gives no location; failures and unfavourable results are reported openly (Section 6.4, Appendix A, Table 13)"
  },
  "caps": [],
  "desk_failures": []
}
```
