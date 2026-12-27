# Review: XPM: Zero-Copy Interoperability for Heterogeneous Network Function Chains

Reviewer role: measurement and modelling. Paper commit 31c2b17d. Rubric 1.0.
I wrote no part of this paper. Confidence: 4.

I read the 28-page PDF with its appendices, and recomputed numbers from `data/`.

## Summary

XPM is a manager that lets rebuilt OpenNetVM (ONVM) processes and in-process native functions share AF_XDP buffers by transferring frame ownership, with reclamation of the frames of a killed ONVM NF.
The paper measures it on one host and finds that forwarding is limited by the kernel path, that the mlx5 driver's transmit copy path causes a deep dip at 128 to 256 B, and that avoiding a copy helps large-frame forwarding but not the encryption chain that motivates the work.
The driver-flag intervention is a good, causal result and the paper is unusually candid, but its first headline effect rests on a baseline that moved by 20% for unexplained reasons, the two-state model is thinly tested and is contradicted by the paper's own 128-byte data, and the comparison with single-runtime systems is unmatched.

## Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem | 2.5 | §6.2 says the scan, encrypt and monitor chain "matches our motivating example", and Table 6 shows no gain there (664.0 against 660.5 kpps; 16.15 against 16.15). The gain appears only when NFs do nothing but forward. The need for a mixed chain is argued in §1, not shown. |
| C2 Novelty | 3.0 | Shared UMEM and home-pool return are in CNDP, and mbuf/UMEM zero copy is in the DPDK PMD (§8). New: permanent pinned mbufs for ONVM secondaries plus a frame audit and recovery that span both runtimes. The copy path, its 128/10 watermarks and the workaround were public ([1], [15]); the new part is the pool-filling diagnosis. |
| C3 Design | 3.5 | §3.2 to §3.4 give states, invariants and a grace period. Table 11: 20 hardware kills, all audits balance (recomputed). 5,000 fixture attempts. Gaps: all 15 mixed trials (`revision-recovery.csv`) are O2A, A2O recovery is untested and the text does not say so; one frame size; load at most 1.0 Mpps; conservation is audited only at shutdown. |
| C4 Evaluation | 2.5 | §6.4 and Table 9 compare XPM's slower XDP program with baselines on a redirect program, and the ONVM order reverses between campaigns. The same XPM configuration moves by 20 to 23% between campaigns with no cause found. Table 8 controls for one configuration are 0.002% and 5.320% loss. One host, one NIC. Most of this is disclosed, which keeps the score above 2. |
| C5 Modelling | 3.0 | Table 7 is a causal explanation confirmed by intervention (one byte, and the driver flag). The IRQ model fails held-out tests and loses to a constant (Table 13: 10.8% against 9.0%, 29.2% against 28.1%). Equation 3 is post hoc, with 4 informative cells and an unexplained constant. |
| C6 Presentation | 3.0 | Careful prose and a helpful Table 1. Six or more rates for one chain, four search rules and results split over 11 appendices make the main message hard to hold. |
| C7 Reproducibility | 3.5 | Trial-level data and a working model script; failed groups and failed predictions are reported. The PDF calls the artifact "planned" (§5). The 19 December copying session and the §6.3.3, §6.5 and Appendix H campaigns have values only, or nothing, in `data/`. |

Weighted total before caps: 2.9.

## Cap

**K3 (2.5) applies.** The abstract says: "When NFs only forward, the kernel's XDP path limits the rate. Replacing our classifier with a redirect-only XDP program raises it by about 35%". Two conditions are missing.

1. *Kernel build and session.* The classifier chain saturated at 3.80 to 3.82 Mpps on 12 and 13 December (`ingress-figure.csv`; §6.4 says 3.79 to 3.82) and at 3.06 to 3.08 on 25 December. The redirect program reaches 4.14. So the program is 35% faster than the later classifier and 9% faster than the earlier one. Redirect-only XPM was never run on the earlier kernel, so nobody can say which figure is representative. §6.3.2 does write "on the later kernel". The abstract does not, although it gives this kind of warning for the ONVM comparison.
2. *Interrupt placement.* Both queue interrupts share one core, which is on NUMA node 2 while the standalone experiments use node 3 (§5). Giving the transmit interrupt its own core raises the 64-byte classifier rate by 41 to 52% (§6.3.2), more than the XDP program does. The split classifier confirms 4.260 Mpps, above the saturated redirect rate of 4.13 in the shared layout.

This is a judgement about materiality, not about honesty: the body contains both facts. One clause in the abstract would remove most of the problem, and a redirect run on the old kernel would remove the rest.

I considered K2 and rejected it. No abstract claim is false, and the contradicting data are released (and partly visible in Figure 6). K4 does not apply: the kernel-bypass baseline is measured for one NF, and the missing mixed chain over the mlx5 PMD is stated.

## Abstract, sentence by sentence

| Claim | Verdict | Evidence |
|---|---|---|
| Two runtimes, different descriptors, copy or track ownership | Accurate | §2 |
| XPM lets compatible ONVM NFs share buffers with native NFs written to its interface | Accurate | §3; "native" means in-process callbacks, which the sentence says |
| Permanent descriptor, home pool, transfer, reclaim | Accurate within the fault model | §3.2, Table 11 |
| One host, one queue per port | Accurate | §5 |
| The kernel's XDP path limits the rate when NFs only forward | **Misleading by omission** | True for two interrupts on one core. See K3, point 2 |
| Redirect-only raises it by about 35%, to 4.14 Mpps | **Misleading by omission** | Arithmetic right (35.5%, from 2 and 4 trials). See K3, point 1 |
| 128 to 256 B meet a second limit; copying costs up to 62% | Accurate | 62.3% at 256 B, 48% at 192 B, 27% at 128 B |
| Backlog grows to the whole pool, so the slow state lasts as long as the load | **Misleading (overgeneralised)** | Shown at 192 B only. At 128 B the send queue is almost never full. See weakness 2 |
| Disabling the copying avoids it | Accurate | Table 7; saturated rate 3.98 to 4.01 Mpps with the flag off |
| Transfer carries 38 to 39% more at 1518 B; none more when encryption limits | Accurate, but over-precise | 38.9% on 19 Dec. On 25 Dec the confirmed rates give 53%; 38% uses a copying rate that failed its confirmation (4 of 5). Other defensible pairs give 29% to 55% |
| The adapter uses about half the CPU cycles per packet at the same load | Accurate arithmetic, incomplete | 11.4 against 21.4. The metric counts polling cores (weakness 5) |
| Neither design leads at every size and session | Accurate | Table 3 |
| 10 to 29% slower than FLASH and ONVM over AF_XDP, earlier campaign reversed | Accurate | Recomputed −10.3 to −28.6%. It does not say that the baselines run a faster kind of XDP program |
| ONVM over the NIC's own driver is about twice as fast | Roughly accurate, conditions missing | One NF, XPM with its classifier: 2.13, 1.89, or 1.70 without the back-off |
| 20 kills, every buffer accounted for, 92.6 ms median gap | Accurate | Recomputed 92.6 ms and 0 unaccounted. It pools ONVM-only trials (about 51 to 54 ms medians) with mixed ones (86 to 96 ms) |

No sentence is false.

## Recomputed numbers

| Quantity | Paper | Mine |
|---|---|---|
| Saturated 1024 B, redirect and classifier | 4.14, 3.06 | 4.141, 3.057 |
| Loss of capacity at 256 B | 62% | 62.3% |
| Equation 3 constant | 160 ns | 160.3 ns |
| Equation 3 worst error, 13 cells | 3.7% | 3.66% (mean 1.16%) |
| Rate times p99 RTT over the pool, 192 B | +0.2 to +1.0% | +0.16 to +1.01% |
| IRQ model and constant, first set | 10.8%, 9.0% | 10.8%, 9.0% |
| IRQ model and constant, second set | 29.2%, 28.1% | 29.2%, 28.1% |
| Repeat-last-rate predictor | 7.8% (16.4% with 19 Dec) | 7.8% (16.4%) |
| H3 errors at 300 and 400 ns; held-out | at most 3.1%; 1.1%, 1.8% | 3.0%, 1.8%; 1.1%, 1.9% (from rounded rates) |
| Cycles per packet, fused and XPM, 1518 B | 11.4k, 21.4k | 11,363, 21,378 |
| Cycles per second at common load | 14.9 to 15.2 G, 28.0 to 28.3 G | 14.91 to 15.20, 28.05 to 28.28 |
| One-kind chains, Table 9 | −10 to −29% | −10.3 to −28.6% |
| Recovery median and range | 92.6 (50.8 to 103.5) ms | the same |

Every number I checked reproduces. My objections concern what the numbers support.

## Strengths

1. The driver intervention is a model of how to establish a cause: outcomes registered first, a one-byte change, a flag, a second program without NFs, and direct counters.
2. Rate times delay against the buffer pool is a neat, cheap diagnostic, and the difference is large (100% of the pool against at most 15%).
3. The paper reports results against itself: failed registered predictions, the 19 December session, faster baselines, and a predictor that beats the model.
4. The baseline set is broad: two adapters, FLASH, ONVM over AF_XDP, ONVM over mlx5, xdpsock and testpmd.
5. The ownership protocol and its recovery rules are specified well enough to criticise.

## Weaknesses, most important first

**1. The main configuration is not stable, and the cause is unknown (§6.3.2, §6.4, Tables 8, 9 and 17, Appendix I).**
The same XPM classifier configurations lost 20 to 23% between campaigns: 3.80 to 3.06 Mpps saturated in the mixed chain, and 4.21 to 3.234 with one ONVM NF. The shift is as large as most reported effects. It reverses the ONVM ranking and changes the XDP-program effect from about 9% to 35%. On a single day, 19 December, the 128-byte classifier chain confirms 2.417, 2.943 and 2.953 Mpps in three experiments. The Table 8 controls at 128 B and 3.20 Mpps lose 0.002% and 5.320%. The kernel build is the obvious suspect and the old kernel was never booted again. Appendix A rules out only one pair of XPM builds, both on the new kernel.

**2. The two-state model claims more than its evidence (§4 Equation 3, §6.3.1, Figure 5).**
- *It is not a prediction.* The paper says so. Of 13 checks, 9 equal a constant, and the 4 others cover two sizes (128 and 192 B) and one repeat of the calibration size with the other program. The only baseline is a constant that ignores a known copy path.
- *128 B does not fit the mechanism.* The text supports "the send queue is the bottleneck" with send-queue-full events of 21 to 60 per 100 frames at 192 and 256 B. In the four saturated 128-byte trials of the same file the figure is 0.2 to 0.9, with 98 to 99% of frames copied. The authors' script computes and prints this value. The paper omits it. This is also the size with the largest model error.
- *An earlier session contradicts the 128-byte bound.* On 12 and 13 December the classifier chain delivered 3.738 Mpps at 128 B under 20% loss, 20% above the model's 3.12 and close to that session's 64-byte rate. Loss was not monotonic: 11.0% at 3.28 Mpps offered, 0.3% at 3.37, 7.2% at 3.51. The points are in Figure 6. §6.3.2 discusses only 64 and 1024 B there. The overload did not hold that trial in the slow state, contrary to "lasts as long as the load does".
- *The constant has no explanation.* 160 ns per 64-byte line is about 0.4 GB/s. The paper rules out memory copying and interrupt work and then points to the NIC without a measurement. Reference [15] gives a check the paper does not use: with four queues, that report shows about 9.4 Mpps at 128 B and 7.8 at 256 B, a 17% fall where Equation 3 gives 50%.
- *Bistability is asserted, not tested.* At 192 and 256 B, every XPM trial above the copying rate is slow and every one below is fast, which an ordinary capacity limit also produces. The better evidence is at 128 B, where three trials at 3.306 Mpps lost 0.0, 7.2 and 0.0%, and in xdpsock. The paper does not use the first. Nobody lowered the load within a trial.
- *Little's law needs the mean delay.* The paper uses p99, so the product is an upper estimate. It exceeds the pool in all ten trials, which is consistent with that bias.
- The registration file states that archived 64- and 128-byte "adapter and XPM trials copied fewer than 20% of frames". The paper says that the copy counters of the other 128-byte trials were not checked. One of the two needs correcting.

**3. The comparison with single-runtime systems is unmatched, and the matching run is missing (§6.4, Table 9).**
XPM runs a classifier, and both baselines run a redirect program. The paper calls the effect "unknown" and says that it has not run redirect-only XPM on these chains. That run needs no new code. As it stands, the "10 to 29%" in the abstract measures a program choice and an architecture together. Also, on 12 and 13 December XPM with one native NF appears as 3.95 Mpps in §6.4, where FLASH leads with 4.05, and as 4.67 in Appendix H, which would lead FLASH by 15%. §6.4 mentions "another CPU layout" but not the higher figure.

**4. The loss-limited rate is an unstable estimator, and its uncertainty is not reported (§5, Table 3, Appendix J).**
- Ranges and error bars cover delivered rate at a fixed offered rate. They are about 0.1% wide by construction and say nothing about the threshold. Between sessions the same cell moves by up to 55% (64 B: 3.62, 1.76, 3.94).
- Passing is close to a coin toss near the limit. Redirect XPM at 1024 B and 3.954 Mpps passes 4 of 5, then 1 of 5.
- Repeating a group after 3 or 4 passes is optional stopping. It is allowed in some comparisons and not in others.
- Resolution differs within comparisons. §5 promises to say where this matters, but Table 10 does not: xdpsock at 64 B passed at 3.835 and failed at 4.29 Mpps, a 12% gap, and its 3.758 is then set beside XPM's 3.754 to 4.001.
- The saturated rate, which the paper introduces as the remedy, rests on two 5-second trials per cell in one session for the adapter comparison.

**5. Cycles per packet counts polling cores (§6.1, abstract).**
Cycles per second are constant at every common load (15 G for the fused adapter, 28 G for XPM). The body and §7 say this and advise reporting the core budget. The abstract gives "about half the CPU cycles per packet" without it. §5 defines a useful-work metric that could answer the real question, and the paper never reports it for XPM against the adapters. Latency at common load, which is in the data and is nearly equal (149 against 150 µs at 1518 B), is not reported either.

**6. The operational model adds little (§4, §6.3.3, Appendix B).**
The bottleneck bound with low-load demands is wrong by factors of 1.6 to 7.5. The IRQ model loses to a constant on both sets, and the corrected version ties. The one success, H3, tests imposed work: a predictor with zero NF demand, min(C, 1/W), already comes within 7.3% on Figure 7 and 6.0% on the held-out pair, one point of which lies on the plateau. This is a check of the added delay, not a model of the system.

**7. The motivating workload shows no benefit (§6.2, Table 6).**
It runs at 24 MB/s of payload at 1518 B with software AES. No workload between forwarding and that extreme is measured, so the reader cannot tell where transfer starts to pay. The adapters were not run on this chain.

## Questions for the authors

1. What does redirect-only XPM reach on 6.8.0-138, and what does the classifier reach there today?
2. Why is the send queue almost never full at 128 B while 98% of frames are copied? What limits that case?
3. How do you reconcile 3.74 Mpps at 128 B on 12 and 13 December with a persistent copying state?
4. If the load is lowered from 3.0 to 1.8 Mpps within a 256-byte trial, does the system stay slow?
5. What are the median and mean RTT in the ten 192-byte trials?
6. What is the useful work per packet for XPM and the fused adapter?
7. Did any failure trial cross from native to ONVM?

## Fixes most likely to raise the score

1. Boot 6.8.0-138 and run both XDP programs, interleaved, then do the same on 6.8.0-149. Explain or bound the drift. This addresses C4 and the cap.
2. Until then, add the kernel build and shared interrupt core to the abstract's 35% sentence, and limit the pool claim to the sizes where it was measured. Wording alone can remove the cap.
3. Run redirect-only XPM in Table 9.
4. Sample outstanding transmissions, free frames and the copy counter every 10 ms, with a step up and a step down in load. This would turn the metastability claim into a finding and could move C5 to 4.
5. Report the 128-byte queue-full counts and the earlier 128-byte trials beside Figure 5. Register predictions for new sizes (for example 65, 160 and 224 B) and for split interrupts before measuring.
6. Report threshold uncertainty across sessions, for example a fitted pass probability against offered rate.
7. Sweep NF cost between forwarding and AES to find where transfer stops paying.

## Desk checks

| Check | Result |
|---|---|
| D1 | Pass. Technical content ends on page 20. The call allows unlimited appendices, but reviewers need not read them, and §6.1 leans on Appendices I and J |
| D2 | Pass for the PDF. I did not audit the artifact |
| D3 | Pass (§5). It lists tasks and tools; the call asks for the extent of use |
| D4 | Pass on a sample. I confirmed [1], [5], [7], [15] and [38] on the web. I did not check the others |
| D5 | Fail in the PDF: §5 names the artifact's contents but not where it will be hosted. The submission form may cover it |
| D6, D7 | Cannot be judged from the PDF |

## Limits of this review

I had derived data, not raw captures. The 19 December copying trials, the TCP, independent-chain, chain-length and stage-demand campaigns could be checked only against listed values, or not at all. The figures from reference [15] come from reading that public issue.
