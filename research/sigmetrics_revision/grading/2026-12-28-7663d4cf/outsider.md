# Review: XPM: Zero-Copy Interoperability for Heterogeneous Network Function Chains

- Reviewer: non-specialist SIGMETRICS reader (performance evaluation of storage and distributed systems). I know AF_XDP, DPDK and OpenNetVM by name only.
- Paper commit: 7663d4cf. Rubric 1.0. Confidence: 2.
- Involvement: I wrote no part of this paper.
- Basis: **the paper only** (28 pages, with appendices). I had no data, code or earlier reviews, and I checked no reference. The recomputations below use only numbers printed in the paper.

## 1. Summary

XPM is a user-space manager that lets OpenNetVM (ONVM) network functions, which are DPDK processes, and in-process functions written to an AF_XDP-style interface pass the same packet buffers to each other without copying, and that recovers the buffers of a killed ONVM function. The paper then measures what limits such a chain on one host: loss at the NIC receive queue, one core that serves both ports' interrupts, and an mlx5 driver path that copies frames of 128 to 256 bytes under backlog and cuts the redirect-only chain's saturated rate by up to about 60%. It reports that XPM is no faster than running the native functions inside ONVM, costs about twice the CPU cycles at equal load, gives no gain on the motivating scan-encrypt-monitor chain, and in the latest tests is slower than single-runtime systems.

## 2. Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem and significance | 2.5 | §1 argues the need with one hypothetical operator and one supporting citation (MiddleNet). The motivating chain shows no gain from transfer (§6.2, Table 6), and the adapters were not run on it. Recovery was exercised on that chain (10 of 20 trials, §6.6), which keeps this above 2. |
| C2 Novelty | 3.0 | Unmodified-source ONVM NFs and native NFs sharing frames, with a crash sweep over both, is a capability no compared system has (§3.2, §3.4). The parts are known: CNDP shares a UMEM, keeps per-frame headers and returns buffers home (§1, §8). The driver effect and its workaround were already reported [15, 23]. |
| C3 Design and correctness | 3.5 | Clear state machine and two invariants (§3.2, Fig. 3), 20 hardware kills with balanced audits, and 5,000 randomized fixture attempts (§6.6). Kills are at 64 B and 0.5 to 1.0 Mpps, all mixed ones in the O2A direction. The audit is at shutdown only, and no counts from the per-transition validation builds are reported. |
| C4 Evaluation soundness | 2.5 | Extensive and honest, but Table 9 compares XPM's slow XDP program with baselines on the fast one, and both orders reversed between campaigns (§6.4). An unexplained drop of about 20% sits between the two kernel builds. All mixed-chain comparisons use an interrupt layout the paper shows to be poor (§6.3.2). One host, one NIC family. |
| C5 Modelling and insight | 3.0 | The copy-path cause is confirmed by two interventions, one extra byte and the driver flag (Table 7). Eq. 3 fits four informative points but was written after the data, and its constant c is unexplained. Eq. 2's held-out test has one informative point. The registered interrupt model loses to a constant (Table 13). |
| C6 Presentation | 2.5 | The first abstract paragraph and Fig. 5 work for an outsider. The main message does not hold together across a system paper and a measurement paper, and §6.1, §6.2 and §6.4 need the reader to track dates, builds, programs and search rules. Some same-configuration numbers conflict without explanation (App. J). |
| C7 Reproducibility and integrity | 3.0 | Disclosure is very good: failed groups, negative results, a session that contradicts the claim (Tables 3, 13, App. J, K). The artifact is only "planned" (§5), with no location. |

Weighted total, from `score.py`: **2.8, weak reject**.

## 3. Caps

None applied.

- **K2 (false headline claim):** no. I found no false abstract sentence.
- **K3 (misleading without an omitted condition):** considered for three sentences: 27-62%, 38-39%, and the FLASH and ONVM gaps. Each should be fixed (section 4), but the direction and rough size survive, and the last omission works against the authors.
- **K4 (missing strongest baseline):** no. The paper says it did not build a mixed chain over the mlx5 DPDK driver and that this could beat every mixed chain measured (§6.4).
- **K5:** no criterion is at or below 2.0.

## 4. The abstract, sentence by sentence

| # | Sentence | Clear? | Supported by the body? |
|---|---|---|---|
| 1 | Operators may want to combine two kinds | Yes | Argued, not shown. No count, deployment or user. |
| 2 | OpenNetVM runs each NF as a DPDK process | Yes | Yes, §2 |
| 3 | AF_XDP is a Linux socket type | Yes | Yes, §2 |
| 4 | Different descriptors and pools, so copy or track ownership | Yes | Yes. "That keeps both" quietly excludes the adapter, the simplest alternative. |
| 5 | We present XPM | Second reading only. "In-process AF_XDP interface" means existing AF_XDP programs must be ported, which I learned on p. 1 and p. 3. | Yes, §3 |
| 6 | Transfers ownership and reclaims a failed NF's buffers | Yes | Yes, §3.2, §6.6 |
| 7 | One host, one queue per port, one core for both interrupts | Yes, and good to state | Yes. It does not say this layout is a choice that costs a lot: a second interrupt core gives 41-52% at 64 B (§6.3.2). |
| 8 | Most loss at the NIC receive queue; about 4.1 Mpps with redirect | Yes | Both halves are supported, but by different setups. Loss location comes from the classifier on build 138 (Table 1); the 4.1 Mpps comes from redirect on build 149. In a later set the counter matches the missing packets in the median, but covers as little as 0.17 of them in one run. |
| 9 | 128 to 256 B meet a second limit | Yes | Yes for redirect. With the classifier, 128 B shows no drop (Table 2: 3.11 against 3.09 at 64 B). |
| 10 | The driver copies, and XPM loses 27-62% of capacity | Yes | **Partly.** §6.3 never derives this range. It matches 3.01 and 1.56 against the 4.14 Mpps seen at *other* sizes. The paper's own same-size control gives 25% at 128 B (4.00 to 3.01) and 61% at 256 B. It holds for redirect only; from Fig. 5 the classifier loses about 0%, 32% and 49%. |
| 11 | 64 and 1518 B do not reveal it; disabling avoids it | Yes | Yes, Fig. 5, Table 7 |
| 12 | Sharing pays off only in some chains | Yes | Yes |
| 13 | 38-39% more 1518-byte packets, no more under encryption | Yes | **Partly.** Table 4 gives 39% and 53%. The 38% uses a copying rate (2.040 Mpps) that *failed* confirmation. The body's own bounds are 30% to 55%. The narrow range looks like a repeated measurement and is not one. The encryption half is supported (Table 6). |
| 14 | The adapter uses about half the cycles; neither leads everywhere | Yes | Yes, Tables 2 and 3. Half is the fused adapter (0.53); the dedicated one is 0.77. |
| 15 | XPM trails FLASH by 10-12% and ONVM over AF_XDP by about a quarter | Yes | The numbers match Table 9. **Omitted:** the order was the opposite in earlier campaigns (XPM 15-17% ahead of FLASH, 3-6% ahead of ONVM), and FLASH is one session. "In our latest tests" hints at this but does not say it. |
| 16 | ONVM on the DPDK driver is 1.7-2.1x as fast | Yes | Yes, §6.4 |
| 17 | 20 terminations, every buffer accounted for, 92.6 ms median gap | Yes | Yes, Table 11. The median pools two populations, 52 ms (5 ONVM-only) and 95 ms (15 mixed). The mixed value is the relevant one. |

No sentence is false. Sentences 10, 13 and 15 need rewording.

**After the abstract and introduction only**, I could state the problem (two packet runtimes, incompatible buffers), the idea (one buffer region, move ownership) and one result (a driver copies mid-size frames under load). I could not say why I would deploy XPM. The introduction says it is not faster, costs about twice the cycles, and that the alternative is "simple and fast".

## 5. Where I got lost

- **p. 2, findings 2 and 4.** "Leaner adapter", "slower classifier program" and "one-port ONVM chain" appear before they are defined (§6.1, §3.6, §6.4). I could not judge "10% below" without knowing the two chains use different ports and interrupt cores.
- **p. 3.** "Softirq", "NAPI poller", "XSKMAP" and "IRQ affinity" arrive in two sentences without explanation, yet the main bottleneck argument rests on them.
- **p. 7, §3.4.** The "non-deferred" and "deferred" drop paths come in mid-paragraph. I could not tell which one XPM uses until §6.6.
- **pp. 8-9, §4.** Equation 3 models a driver effect that is only described on p. 14.
- **pp. 10-12, §6.1.** Table 2 shows XPM ahead at every size, the next paragraph says the lead is not general, Table 3 has -51.3% in one cell, and Appendix J has a replay that contradicts another recheck. The conclusion ("similar") is right but takes two pages.
- **pp. 12-13, §6.2.** For one cell I had to hold 39%, 53% (table only), 38%, 30% and 55%.
- **pp. 14-15.** I followed the pool argument, then learned that it covers 192 B with latency data, not 128 B.
- **pp. 17-18, §6.4.** Build changes, back-off effects, unmatched programs and reversed orders all qualify one small table. I lost the thread here completely.
- **pp. 23-24, Appendix B.** Two baselines, two demand definitions and two sessions change which predictor wins. I take away that the model does not predict.

**Terms undefined or defined late:** repaired PMD (used in §6.1 and Table 9; §5 describes a "source patch" but never uses the name), classifier (p. 2, defined p. 7), censored points (p. 10), XSK, softirq, NAPI, EAL, memzone, skb, C0 residency, NEXT action. "Capacity", "saturated rate", "overloaded rate", "confirmed rate", "loss-limited rate" and "PDR" need one definition box.

**Figures and tables**

- Fig. 5 is the best figure and carries the main finding. Figs. 1, 2 and 4 are clear.
- Fig. 3 omits the drop path from Native to Free that step 4 of §3.2 describes.
- Fig. 6 is clear. Its axis does not start at zero.
- Fig. 7 overplots four series in small panels and I could not read it.
- Table 1 is very useful. It also shows the problem: 16 rows over two kernels, two programs and 13 dates.
- Table 9 needs a matched-program column more than any other table.

**One message?** No. Pages 1 to 7 sell a mechanism. Pages 10 to 19 show that the mechanism rarely matters for speed, and that a driver path and an interrupt core do. Either could be a paper.

## 6. Numbers for what looks like the same configuration

Same four-NF mixed forwarding chain, Mpps, loss-limited unless noted:

| Program, size | Values reported | Spread |
|---|---|---|
| Classifier, 64 B | 2.320 (§6.3.2, 19 Dec), 2.805 (Table 4, 19 Dec), 2.930 (Table 17, 19 Dec), 2.940, 3.011 (25 Dec) | 21% within one day |
| Classifier, 128 B | 2.417 (Table 17) and 2.953 (Table 4), both 19 Dec | 18%, "not explained" (App. J) |
| Classifier, 1518 B | 2.624, 2.811, 2.867, 2.902 (build 149); 3.69 (build 138, §6.2) | up to 29% |
| Redirect, 64 B | 1.76, 3.62, 3.94 | 55%, one bad 5 s trial |
| Redirect, 128 B | 2.19, 2.89, 3.08, 3.20 | 32% |

The paper discloses most of these. They are still larger than most of the effects it ranks: XPM against the adapter 2-8% outside 128 B and one outlier, FLASH 10-12%, transfer at 512 B 5-18%. The saturated rates are much steadier and should lead the comparison.

**Search granularity.** 3.234 fills three of six XPM cells in Table 9. 4.287 appears twice there and again as a failing rate in the text. xdpsock reads 3.758 at three sizes. 3.858 is exactly 0.9 x 4.287, and 2.911 is 0.9 x 3.234. So the percentages in Table 9 are differences between points of a coarse grid. The paper says so for xdpsock, not beside Table 9.

**Recomputed from printed values:** copy/transfer 38.9%, 53.1%, 37.8%; Table 9 gaps -10.3 to -28.6%; mlx5 ratios 2.13, 1.89, 1.70; cycle ratio 0.53; Eq. 3 at 3.13, 2.08, 1.56 Mpps; 32,768 / 2.13 Mpps = 15.4 ms; H3 at 3.00 and 2.31 Mpps; mean errors of the interrupt model 10.7% and 29.4% (paper: 10.8% and 29.2%, rounding). All agree except the 27-62% range in section 4.

## 7. Strengths

1. **The copy-path study is good measurement work.** It has a clear symptom, two independent interventions (one byte, one flag), a second program that shows it too, and a lesson: a zero-copy API does not guarantee a zero-copy path, and testing only the smallest and largest sizes hides it.
2. **The rate-times-delay check is neat.** At 192 B the product equals one port's buffer pool within 1%, at every offered load. I would use this on storage queues.
3. **Unusual honesty.** The paper reports a reversed order, failed registered predictions, a better constant predictor, and that its own system is slower.
4. **The ownership protocol is explained well enough for an outsider.** The kill experiments on hardware are the right test, and the fault model is stated.
5. **The added-work experiment (Fig. 6)** shows cleanly that a demand measured at low load gives the wrong bottleneck on polling systems.

## 8. Weaknesses, most important first

1. **The motivating scenario does not show a reason to use XPM (§1, §6.2 Table 6, §6.1).** On scan-encrypt-monitor, transfer and copying give the same rate at 1518 B and copying is slightly ahead at 64 B. The chain delivers 16.15 kpps, about 0.2 Gb/s on a 100 Gb/s port. The encryptor is a software AES sample at over 40 us per packet, about 80 cycles per byte if the clock is near 3 GHz, so the experiment could not have shown a benefit. The paper itself computes that transfer helps only when every NF needs less than about 500 ns, but measures nothing between forwarding and 40 us. The adapters were not run on this chain. What remains is recovery, and there the adapter was not killed; its behaviour is read from source, and the paper says the same protocol could be added to it.
2. **The single-runtime comparison is unmatched and unstable (§6.4, Table 9, abstract).** XPM runs a classifier that costs the mixed chain about 26% of its saturated rate, and both baselines run a redirect program. The paper says "we have not run redirect-only XPM on these chains", although the program exists and is used in §6.1. Both orders were the opposite two weeks earlier. The reader learns neither the size nor the sign of the cost, yet the numbers are in the abstract.
3. **An unexplained 20% shift runs under the whole evaluation (§6.4, §6.2, Table 1, App. A).** Between kernel builds 138 and 149, one-NF XPM fell 23%, the mixed chain's saturated rate about 20%, and the 1518-byte chain 21-29%. The cause is unknown, and no experiment runs one binary on both kernels in one session. Loss location, the common-load cost of copying (Table 5), both crossing directions and chain length come from the old build; the headline rate comparisons come from the new one.
4. **The capacity analysis describes a layout the paper shows to be poor (§6.3.2, Table 8).** One core serves both interrupts, on a different NUMA node from the NIC. A second interrupt core raises the 64-byte classifier rate from 2.32 to 4.26 Mpps, or 41-52% against other sessions. That is more than the XDP program change (35%) and is the most useful advice here for an operator. It is missing from the abstract, the four findings and the conclusion, and no adapter or copying comparison uses it. "The kernel path sets the rate" may mean "we gave the kernel one remote core".
5. **The models add little beyond the measurements (§4, §6.3, App. B).** Eq. 3 has three calibrated rates and four informative checks, was written after the data, and its 160 ns per line is five to seven times a normal copy, with no confirmed cause. Queue size, which the paper says would separate the two explanations, was not varied. The pool argument uses p99 where Little's law needs the mean and has latency data at 192 B only. The held-out test of Eq. 2 has one informative point (400 ns), where 92% of the demand is imposed. The interrupt model loses to a constant, and the ranking changes with the session.
6. **CPU cost is reported but not resolved (§6.1).** XPM burns about 28 billion cycles per second at every size against 15 for the fused adapter, so the metric counts polling cores. The paper says this. What matters then is throughput at an equal core budget with more than one queue, and every result is single-queue.
7. **The driver finding is narrow and partly known (§6.3.1).** The lower rate, the sizes and the workaround are in [15], and a patch is in [23]. The new part, persistence under overload, is shown for one NIC family, one driver version and mainly one application. xdpsock enters the slow state in only 2 of 3 and 1 of 3 trials. Load was never lowered within a trial, so hysteresis is suggested and not shown.
8. **Search rules differ within comparisons (§6.1, App. K).** XPM is bracketed to 0.5% and the fused adapter to 2.9% at 1518 B, and back-off is 5% or 10% depending on the campaign. This is disclosed, but the reader must correct each headline by hand.
9. **Recovery is tested gently (§6.6).** 64 B only, at 0.5 to 1.0 Mpps, one direction (O2A), no kill under overload or in the copying state, and no baseline system. A gap near 95 ms on mixed chains is mostly process start time.

## 9. Desk checks

| Check | Result |
|---|---|
| D1 page limit | **Unclear.** The main text ends on p. 20 and references on p. 22. Six pages of appendices (pp. 23-28) follow, and some main claims rest on them (App. B, J, K). The authors must confirm that appendices do not count. |
| D2 anonymity | Pass, from the PDF |
| D3 AI use | Pass, §5 |
| D4 references | Not checked, no web access |
| D5 artifact declaration | **Incomplete in the PDF.** §5 says what is planned, not where it will be. |
| D6, D7 | Cannot be seen from the PDF |

## 10. Questions for the authors

1. What does redirect-only XPM reach on the Table 9 chains, interleaved with FLASH and ONVM?
2. Does the 20% drop follow the kernel build if you boot 138 and 149 on the same day with one binary?
3. How do XPM, the adapters and copying compare with two interrupt cores next to the NIC?
4. With an encryptor that uses AES instructions, or NFs of 100 ns to 5 us, where does transfer start to win?
5. What happens to an adapter chain when you kill one of its NFs?
6. How is 27-62% computed, and why is the denominator not the same-size rate with copying disabled?
7. If you enter the copying state and then lower the offered load, does the chain recover, and at what rate?
8. CNDP exchanges packets with DPDK through memif (§8). Is it a possible baseline for joining the two worlds, and why was it not measured?
9. How many transitions did the validation builds check, and with what result? Where are the predictions registered?

## 11. What I would take away for my own work

- Sweep the sizes between the usual extremes. Drivers switch strategy at thresholds.
- Compare rate times delay with the buffer pool to find a system stuck in a slow state.
- On polling systems, report cycles together with the core budget.
- Interleave baselines in one session. A minor kernel update coincided with a 20% shift here.

I would not take away a reason to deploy XPM.

## 12. Fixes most likely to raise the score

1. **C4:** rerun Table 9 with redirect-only XPM in at least two interleaved sessions, and lead with saturated rates. This is cheap and removes the largest unmatched comparison.
2. **C1:** run transfer, copying and the fused adapter on the scan-encrypt-monitor chain with a hardware-AES encryptor, plus a sweep of NF cost from 0 to 5 us. Kill an adapter NF and show what is lost.
3. **C4:** repeat the main comparisons with split, NIC-local interrupts, and put that lever in the abstract and conclusion.
4. **C4, C5:** boot both kernels and settle the 20% drop.
5. **C5:** vary the send-queue size to explain c, step the load down within a trial to test hysteresis, and predict a new case before measuring it.
6. **C6:** choose one message. I suggest the measurement story, with XPM as the vehicle. Move session histories out of §6.1, §6.2 and §6.4, define terms once, and fix abstract sentences 10, 13 and 15.
7. **C7:** publish the anonymized artifact and give its location.
