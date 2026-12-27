# Review: XPM: Zero-Copy Interoperability for Heterogeneous Network Function Chains

**Rubric version:** 1.0. **Paper commit:** 55397886.
**Reviewer role:** non-specialist SIGMETRICS reader. My field is performance evaluation of storage and distributed systems. I have not used AF_XDP, DPDK or OpenNetVM.
**Involvement:** I wrote no part of this paper and have not seen earlier reviews or scores.
**Basis:** I had only the PDF (27 pages) and its extracted text. I did not open the data folder, the repository or the web. The recomputations below use numbers printed in the paper, so they test internal consistency and not the raw data.
**Confidence:** 3. High on method and modelling, low on whether a specialist would call the parts obvious.

## 1. Summary

XPM is a user-space manager that lets packet-processing functions written for OpenNetVM (ONVM) and functions written over AF_XDP pass the same buffers to each other without copying, by giving each buffer a permanent DPDK descriptor, a home pool and an owner tag. The paper reports that a four-function mixed chain, when overloaded, delivers 4.14 Mpps, close to a plain AF_XDP forwarder; that a small-packet copy path in the mlx5 driver traps the system in a slow state and is captured by a four-parameter formula; and that a simpler adapter reaches similar loss-limited rates with about half the CPU cycles. It concludes that XPM is not a faster forwarder, and is useful when existing ONVM functions and native functions must share a chain and a failed ONVM function must not leak buffers.

## 2. Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem and significance (15%) | 2.5 | The need is argued only ("may hold", "may want", abstract and §1). On the motivating scan, encrypt and monitor chain, ownership transfer gives no gain (Table 6), and the adapters were not run there (§6.2). Buffer recovery does run on that chain (§6.6), which keeps this above 2. |
| C2 Novelty (20%) | 3.0 | §1 and §8 credit CNDP with shared memory, per-frame descriptors and home-pool return. New parts are the permanent DPDK mbuf for ONVM processes and recovery across both runtimes. §6.1 says the same protocol "could be added to an adapter". The persistent driver copy state (§6.3.1) is a useful new observation. |
| C3 Design and correctness (10%) | 3.5 | Ownership states, two invariants, a boundary check and grace-period retirement are specified (§3.2 to §3.4, Fig. 3). 20 hardware kill trials and 5,000 fixture attempts (§6.6). Kills are at 0.5 to 1.0 Mpps and 64 B only, the fixture uses a model of the manager, and the results of the validation builds in §3.4 are never reported. |
| C4 Evaluation soundness (25%) | 2.5 | The "one kind of NF" claim rests on unmatched programs and reversed in an earlier campaign (Table 9, §6.4). XPM's own rate fell from 4.21 to 3.234 Mpps with no known cause. The same mixed chain is reported at 3.69 Mpps and at 2.62 to 2.90 Mpps (§6.2, Tables 2 and 4). No adapter was killed, and no adapter latency is given. |
| C5 Modelling and insight (15%) | 3.5 | A causal explanation confirmed by a driver-flag intervention (Table 7). Equation 3 beats a constant on held-out settings, 1.7% against 40% (§6.3.1). It was written after the data, only about three held-out points test it, and the interrupt model fails (Table 13). |
| C6 Presentation (10%) | 2.5 | The abstract and introduction are understandable. After that I lost the thread at §6.1, §6.3.2, §6.4 and Appendix B. There are many names for throughput, and one configuration has several rates with no explanation where they appear. |
| C7 Reproducibility and integrity (5%) | 3.0 | Unusually open about negative results (§6.1, §6.4, Table 13, Appendix A). The artifact is "planned" (§5) with no location. |

**Weighted total: 2.9 of 5. Weak reject.** No cap applies.

## 3. Caps

None applied.

- **K3 (closest call), the model sentence.** The abstract says the model "predicts the saturated rate of twelve others". §6.3.1 says "it explains them and has not been tested on new ones". Most of the twelve are also trivial (weakness 4). I call the sentence overstated and it must be qualified. I do not apply K3, because the twelve settings really were excluded from calibration, the error figures recompute, and the body discloses the limit in plain words.
- **K3, the "one kind of NF" sentence.** It omits the unmatched XDP programs and an earlier campaign with the opposite order. The claim runs against the authors' own system and the body discloses both facts, so I treat it under C4 and not as a cap.
- **K4.** The likely fastest option, a mixed chain over the direct mlx5 driver, was not built. §6.4 says so, so the cap does not apply.
- **K5.** No criterion is at 2.0 or lower.

## 4. The abstract, sentence by sentence

| # | Sentence (short form) | Clear? | Supported by the body? |
|---|---|---|---|
| 1 | Operators may hold NFs for two frameworks | Yes | Not evidenced. No survey, citation or deployment. |
| 2 to 3 | What OpenNetVM and AF_XDP are | Yes, well done | Yes (§2) |
| 4 | A mixed chain must copy or track ownership | Yes | Incomplete. The adapter of §1 is a third way, and it is the main baseline. |
| 5 | XPM lets compatible NFs share buffers | Mostly. "Compatible" and "in-process native" are not explained. | Yes, for four named NFs (§3.2). NFs that need ONVM's shared lookup tables are excluded. |
| 6 | Permanent descriptor, home pool, reclaim | Yes | Yes (§3, §6.6) |
| 7 | We measure cost and limits | Yes | Yes |
| 8 | 4.14 Mpps, within 4% of a one-port forwarder | "Redirect-only XDP program" and "saturate" need a gloss | Yes, 2 to 4% (§6.4). Omitted conditions: loss above 5%, separate sessions, and a forwarder with one worker while XPM polls on about eight cores. |
| 9 | Between 128 and 256 bytes the driver copies each packet | Yes | Partly. True at 192 and 256 B. At 128 B, 7% are copied at 3.0 Mpps (Table 7). The driver is one vendor's (mlx5), which the abstract does not say. |
| 10 | Copying persists and removes up to 62% | Yes | Yes, against the 1024-byte rate (1.565 against 4.14). The body also says the fast state is "2.5 times faster", which is 60%. |
| 11 | Model predicts twelve others within 4.0% | Yes | **Overstated.** Post hoc by the paper's own words, and mostly a constant. |
| 12 | 38 to 39% more 1518-byte packets than copying | Yes | Yes, with the slower classifier program. The 38% uses a copying rate that failed one of five trials. Confirmed rates give 53%, so the choice is conservative. This is the best of the five sizes tested. |
| 13 | When encryption limits the chain, no added capacity | Yes | Yes (Table 6). But the encryptor is extremely slow (weakness 3). |
| 14 | Interoperability has a price | Yes | Yes. Latency is a likely second price that is not compared. |
| 15 | Similar loss-limited rates, 1.9x the cycles | Yes | Yes for cycles. "Similar" covers a range from -51% to +37% (Table 3). |
| 16 | Frameworks for one kind are faster in our tests | Yes | **Partly supported.** Programs are unmatched, and the 14 to 15 December campaign, also the authors' test, gave the opposite order. |
| 17 | 20 trials, every buffer accounted for, 92.6 ms | Yes | Yes, with conditions not stated: some trials use SIGTERM, all use 64 B at no more than 1.0 Mpps, and accounting is a shutdown audit. |

**Can I state the problem, idea and result after the abstract and introduction only?** Problem: yes. Idea: yes. Main result: only partly. I could list four findings, but not say which one the paper is about.

## 5. Strengths

1. **The driver copy path is a good finding, well shown.** Adding one byte or changing one driver flag removes the loss (Table 7, Fig. 5). A slow state that the load itself sustains is a pattern this community will recognise. The advice to report the saturated rate next to the loss-limited rate is the part I would use in my own work.
2. **Rare honesty.** The paper reports sessions that disagree (Table 3), a replay that favours the baseline, a model whose registered predictions lost to a constant (Table 13), and cases where simpler designs win.
3. **The metric trap is named.** The paper says that cycles per packet on polling systems mostly count cores (§6.1, §7). The printed numbers agree: 21.4 thousand cycles x 1.312 Mpps = 28.1 billion cycles per second.
4. **The ownership protocol is described well enough to follow**, and Figures 1 to 3 help an outsider.
5. **The printed arithmetic is mostly sound.** I recomputed the transfer gains (1.389 and 1.378), the cycle ratio (1.88), the 62% loss, the 2 to 4% forwarder gap, all six percentages in Table 9, both mean errors for Table 13 (10.8% and 29.2%), Equation 3 at four sizes, and the 221 ns knee. All agree.

## 6. Weaknesses, in order of importance

**W1. The one advantage claimed over the adapter is not measured (§6.1, §6.6).** The paper's own case is that the adapter matches XPM on rate at about half the CPU, so XPM is justified by recovery and by keeping the native interface. For recovery, the text says "We establish this from its source and did not kill an adapter NF". There is no baseline in Table 11 other than an older XPM build. The paper also says the protocol could be added to an adapter, and that a crashing native function stops the whole manager in XPM but only one process in the adapter. So XPM is better for one failure type and worse for the other, and neither is measured. The 20 trials mix SIGTERM and SIGKILL without giving the split. SIGTERM may allow an orderly stop, the case the stock manager is said to handle.

**W2. Unexplained changes in XPM's own rate are as large as the effects being claimed (§6.2, §6.4, Tables 2, 4, 9, Fig. 8).**
- With one ONVM NF at 64 B, XPM fell from 4.21 to 3.234 Mpps, and "we have not isolated the cause".
- The same appears to have happened to the mixed chain, and the paper does not say so. §6.2 reports the O2A chain at 1518 B with the classifier at **3.69 Mpps** (16 December, older kernel build). Table 4 gives **2.902 and 2.811** for what reads as the same chain, size and program, and Table 2 gives **2.624**. The earlier loss-limited rate is even 23% above the later saturated rate of 3.01. The mixed curve in Figure 8 is also near 3.85 Mpps with the classifier.
- So the classifier's cost may belong largely to one kernel build. That affects the statement that it lowers the rate from 4.14 to 3.06, all of Table 9, and Table 4.
- The mlx5 and FLASH comparisons in §6.4 use rates that fall on a few repeated values (3.234, 3.75, 4.287) and a search with 5% resolution and 10% back-off. A 10 to 12% gap is about one step.

**W3. The evaluation does not support the motivating scenario (§6.2, Table 6).** Transfer adds nothing on the scan, encrypt and monitor chain. The reason is that the encryptor handles about 21.5 thousand 1518-byte packets per second, or 32 to 42 ns per payload byte by my arithmetic. The chain delivers 190 Mb/s on a 100 GbE card. That looks like a very slow software cipher. With a modern one, the per-packet cost could fall into the range where forwarding rate and copying matter, which is the range the paper says it did not measure. As it stands, the lesson "a saved copy cannot help when an earlier stage limits the chain" is true by construction. The adapters were not run on this chain, so I cannot tell an operator which design to choose for the paper's own example.

**W4. The model is weaker than the abstract suggests, and its form conflicts with the paper's own theory (§4, §6.3.1, Appendix B).**
- Of the twelve held-out settings, six are above 256 B, where Equation 3 is the calibrated constant. At 64 B it is also the constant, twice. At 128 B with the classifier it differs from the constant by about 1%. Only 192 B (two programs) and 256 B (classifier) test the copy term.
- The form was chosen after the data were seen. The model gives a sharp untested prediction: with the redirect program the rate should drop at 65 bytes. One run would test it.
- Equation 1 says that demands on a shared core add. §2 says transmit work runs in the queue's interrupt context, and §6.3.2 and Appendix B say that the receive and transmit interrupts share one core and add. Equation 3 instead takes the minimum of the two. If they add, I estimate the classifier at 256 B at about 1.38 Mpps, 12% below the redirect program. The paper observes equal rates. Either the copy does not run on that core, or the fitted 23 ns and 154 ns mean something else. The paper does not discuss this.
- The model says nothing about the adapter, which saturates at 2.48 Mpps at 128 B on the same driver, where Equation 3 gives 3.02. The authors did not disable the flag for the adapters, so the largest gap in Tables 2 and 3 (30 to 37% at 128 B) is unexplained.
- The dynamic question is left open: how likely is entry into the slow state, at which load, and does it end when load is reduced? For this venue that is the interesting part of a metastable system.

**W5. A non-specialist loses the thread, and the paper has more than one message (§6).** It is a system paper, a driver study, a modelling paper with four predictors (Equations 1 to 4), and a log of measurement sessions. §6.1 needs Table 2, Table 3, a replay and an appendix recheck to conclude "similar". Throughput appears as PDR, loss-limited, confirmed, saturated, delivered, survey and replay rates. Table 1 promises the configuration behind each answer, but has no row for Figure 6, Table 5, Table 10 or the KNI number.

**W6. Latency against the adapter is missing (§6.1), and the paper does not say so.** XPM's mixed-chain p99 is 158 to 160 microseconds at 1.2 Mpps (Table 5), against 29 to 45 for native chains at half load in a different layout (§6.4). A reader cannot tell whether the second runtime has a latency price as well as a CPU price.

**W7. Sharing the host looks poor, and the introduction does not say so (§6.5, Appendix C).** The motivation is a shared edge host. An idle XPM removes 37% of TCP goodput on its queue and 20% on another queue. Under XPM overload TCP falls to 0.18 or 42 Mb/s. No load below the XPM limit was tested, which is the case an operator needs.

**W8. The best layout found is not used.** A separate interrupt core raises the classifier chain by 41 to 52% at 64 B (§6.3.2), the largest gain in the paper. Every headline comparison uses the shared layout, and the redirect program was not tried with the split one. The abstract and conclusion do not mention it.

**W9. Smaller points.**
- §6.3.1 says confirmed rates are 90 to 102% of saturated "at every size". Table 2 gives 87% for the classifier at 1518 B (2.624 of 3.01).
- Modern AF_XDP PMD reference: about 1 Mpps (Table 10), while ONVM over an older, repaired version of that PMD confirms 3.9 to 4.4 (Table 9). A fourfold gap with no cause suggests a configuration problem. Explain it or remove it.
- "We registered six outcomes" (§6.3.1), but the six are not listed.
- Table 8 controls at the same load are 0.70%, 2.41% and 13.4%. The caption warns about it, but it shows how unstable this operating point is.
- One host, one NIC family and one queue. The paper states this.

## 7. Where I got lost

| Page | Place | Problem |
|---|---|---|
| 1 | Abstract | "Redirect-only XDP program" appears with no meaning until Table 1 on page 10. |
| 2 | Finding 4 | "Its classifier" is used before it is introduced. "FLASH" and "leaner adapter" are not yet defined. |
| 3 | §2 | NAPI, softirq, IRQ affinity, XSKMAP, TAP and KNI are used with little or no explanation. |
| 3 to 4 | §3.1 | EAL, memzone and "external buffer" are not defined. |
| 7 to 8 | §4 | "Low load" and "high load" demands, and H1 to H3, are motivated only on page 16. |
| 9 | §5 | "Censored", "back-off", "survey" and "confirmed" are needed for every table, but the rules are in Appendix H. |
| 11 | §6.1 | Three sessions and a replay with opposite signs. I read this page three times. |
| 13 | Both directions | 3.69 Mpps appears directly after tables showing 2.8 to 2.9 for that chain, with no comment. The KNI paragraph has no connection to the text around it. |
| 14 to 15 | §6.3.2 | "Earlier O2A runs" in Figure 6: which program, build and date? |
| 16 | §6.3.3 | Bounds of 1.58, 3.88 and 10.28 Mpps follow each other. The useful conclusion, that user-space threads are not the limit, is not stated. |
| 16 to 17 | §6.4 | The result, then two qualifications, then a reversal, then an unexplained regression. |
| 23 to 24 | Appendix B | Registered, archived, concurrent and corrected predictions are hard to separate. |

**Tables and figures.** Figures 1, 2, 3, 5 and 7 and Tables 4, 6, 7 and 11 are easy to follow. Table 2 is dense but works. Table 9 is hard to use because its programs do not match. In Figure 9 the four systems overlap near the limit and I could not read a ranking.

## 8. Desk checks (from the PDF only)

| Check | Result |
|---|---|
| D1 | **Not certified.** The body ends on page 20 and references fill pages 21 to 22. Appendices A to H add technical content on pages 23 to 27. The rubric exempts references only, so on a literal reading the paper is over the limit. The authors must check how the call treats appendices. |
| D2 | Pass on what I can see. No names, affiliations or identifying links in the text. I could not check the artifact. |
| D3 | Pass. §5 discloses AI use in implementation, scripts, supervised data collection, figures and editing. |
| D4 | Not checked against sources. I saw no reference that looks invented. Several proceedings entries lack page numbers. |
| D5 | Not shown. §5 describes a "planned artifact package" with no location. |
| D6, D7 | Cannot be checked from the PDF. |

I list no confirmed desk failure in the JSON. D1 and D5 need action.

## 9. Questions for the authors

1. What happens when you SIGKILL an NF in the fused and dedicated adapters under the same load? How many buffers are lost, and after how many kills does the chain stop?
2. How many of the 20 trials used SIGKILL? Do results differ between the signals?
3. Why does the O2A chain at 1518 B with the classifier confirm 3.69 Mpps on 16 December and 2.6 to 2.9 from 19 December? Did the kernel update change the cost of the classifier?
4. On which core does the transmit copy run? If it is the shared interrupt core, why does Equation 3 take a minimum when Equations 1 and 4 add?
5. What do the adapters deliver at 128 to 256 B with the driver copy path disabled?
6. What are p50 and p99 for the adapters at the common load of Table 2?
7. What cipher implementation does the encryptor use, and does it use the processor's AES instructions?
8. What does redirect-only XPM reach with a separate transmit interrupt core?
9. How much TCP goodput remains when XPM runs at 50% or 80% of its limit?

## 10. Fixes most likely to raise the score

1. **C4, C1, C2:** kill NFs in both adapters under the same loads, and report the lost buffers and the outage beside Table 11. This tests the paper's reason to exist.
2. **C1, C4:** run XPM, copying and both adapters on the motivating chain with a realistic cipher, and sweep NF cost between forwarding and encryption. Report where transfer stops helping.
3. **C4:** boot the older kernel once and rerun the classifier chains. Then either explain the 20 to 30% change or drop the results from one of the builds. Rerun Table 9 with matched programs.
4. **C5:** test Equation 3 on settings fixed in advance (65, 96, 160 and 224 B, and the adapters). Reconcile it with the shared-core rule. Measure entry to and exit from the slow state against load.
5. **C6:** choose one message. The strongest is "a zero-copy path can have a hidden slow state, and here is how to detect and model it", with XPM as the vehicle. Use two throughput terms only, define the XDP programs on page 2, and move session history to an appendix.
6. **Abstract:** say that the model was fitted after the measurements, name mlx5, and add the condition or the reversal to the "one kind of NF" sentence.

## 11. What I would take away for my own work

Check the driver counters before calling a path zero copy. Test sizes in the middle of the range and not only the extremes. Report the overloaded rate next to the loss-limited rate, because they can describe different states. Do not use cycles per operation to compare polling systems with different core counts. These lessons are good. None of them needs XPM, and that is the core of my difficulty with the paper as a system contribution.

## 12. JSON

See `outsider.json` in the same folder.
