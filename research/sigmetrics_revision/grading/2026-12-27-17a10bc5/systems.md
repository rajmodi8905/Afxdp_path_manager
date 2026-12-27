# Review: XPM: Zero-Copy Interoperability for Heterogeneous Network Function Chains

- **Reviewer role:** systems and networking (NFV, DPDK, AF_XDP, eBPF/XDP, NIC drivers)
- **Paper version:** 17a10bc5. **Rubric:** 1.0
- **Involvement:** I wrote no part of the paper. I read no earlier review, score, or repository history.
- **Confidence:** 4 of 5
- **Material used:** the whole PDF with appendices, the CSV/JSON files in `data/`, and a few web lookups (DPDK guides, Linux 6.8 mlx5 source, Crossref, the call for papers).

## 1. Summary

XPM is a user-space manager that owns one AF_XDP socket on each of two ports, registers one UMEM, and gives each frame a permanent pinned DPDK mbuf, so that OpenNetVM (ONVM) secondary processes and functions written to XPM's in-process interface can process the same frame without a user-space copy. The paper adds an ownership protocol, reclamation and restart after an ONVM NF dies, an operational bottleneck model, and a single-host measurement study against copying, two adapters over the DPDK AF_XDP PMD, FLASH, ONVM, and forwarding references. The engineering and the disclosure in the body are careful, but the paper's own motivating chain gains nothing from zero copy, a simpler adapter gives similar throughput for about half the polling cores, and the abstract leaves out conditions that change how its two main throughput sentences read.

## 2. Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem and significance | 2.5 | §1 motivates scan, encrypt, monitor. Table 5 shows no capacity gain on it (664.00 vs 660.53 kpps, 16.15 vs 16.15 kpps). Gains appear only with forwarding NFs (Table 1). §2 concedes that NIC sharing does not require AF_XDP. |
| C2 Novelty | 2.5 | §8 credits CNDP with shared UMEM, per-frame headers, and home-pool return. The §6.2 adapter also runs the four stages with zero copy. The new part is the permanent mbuf binding plus an audit and recovery protocol across both runtimes. |
| C3 Design and correctness | 3.5 | §3.2 to §3.4 give a precise protocol and contract. `revision-recovery.csv`: 20 of 20 audits balance. Tests run at 0.5 to 1.0 Mpps, 64 B, and never in the A2O direction. |
| C4 Evaluation soundness | 2.5 | Tables 3, 4, 7, 8 and the 20 December replay. Headlines rest on a best session, unmatched XDP programs, unequal search resolution, and one unexplained kernel-dependent reversal. All of it is disclosed in the body. |
| C5 Modelling and insight | 3.0 | Table 10: driver copy path, predicted and confirmed by intervention. Figure 7: H3 works for imposed NF work. Table 13: the IRQ model loses to a constant (29.2% vs 28.1%). |
| C6 Presentation | 3.0 | Clear prose and honest captions, but results are organised by campaign date under three search rules, and one configuration has two rates on the same page (§6.4). |
| C7 Reproducibility and integrity | 3.5 | Negative results are reported well. Tables 1, 3, 4, 7, 8, 10, 11, 12, 13 recompute. A2O, Figure 6, Figure 7, and Table 2 have no trial-level data in the inputs I had. The artifact is "planned". |

Weighted total before caps: 2.8 (2.775). **Total after caps: 2.5, weak reject.**

## 3. Caps

**K3 applies (limit 2.5).** Two headline sentences are materially misleading without conditions that the abstract omits.

1. *"XPM sustains 3.75-4.00 Mpps at 64, 1024, and 1518 bytes ... comparable to a one-port AF_XDP forwarder without NFs (3.76 Mpps)."* The abstract gives the "best of three sessions" condition but omits two others.
   - **Direction.** The range is only for ONVM to native (O2A). §6.3 reports native to ONVM (A2O) at 3.04 Mpps at 1518 B, 19% below 3.76, and 3.60 and 3.56 Mpps at 64 and 1024 B. Contribution 1 claims both directions.
   - **The reference is a search floor.** `hardware-reference-points.csv` shows five xdpsock survey rates per size. It passes at 3.835 and next fails at 4.290 Mpps, an 11.9% gap. 3.758 is 98% of the last passing grid point. XPM's own figures come from nine rates and a 0.5% gap. In the same paper, AF_XDP systems that do run NFs confirm more than this "forwarder without NFs": FLASH 4.18 and 4.29 Mpps with one NF, and ONVM over the AF_XDP PMD 4.04 and 4.29 Mpps with four (Table 7). The sentence invites the reading that XPM sits near the AF_XDP limit. At 1024 B it is 12% below both.
2. *"At 1518 bytes, XPM confirms 6-8% higher rates than the faster of two zero-copy OpenNetVM adapters in all three sessions, but the order changes between sessions at the other sizes."* This says that 1518 B is the size where the order does not change. §6.2 reports a direct alternating replay on 20 December, at XPM's own 18 December rate of 3.675 Mpps, where the fused adapter passes 5 of 5 trials and XPM passes 3 of 5. By the paper's own criterion the adapter confirms that rate and XPM does not. The text says "this replay favors the adapter". The abstract does not mention it.

A related omission strengthens the case: the abstract gives a 39-53% gain over copying and does not say that the only chain with real NFs, which is also the motivating chain, shows none.

**K1, K2, K4, K5 do not apply.** I found no fabricated number or reference. The contradicting results are in the body, so nothing is hidden. The likely strongest mixed-chain baseline (an adapter over the mlx5 PMD) is missing, but §6.4 says so. No criterion scores 2.0 or lower.

## 4. Abstract, sentence by sentence

| Sentence | Verdict | Evidence |
|---|---|---|
| NFs are often chained on one host; some use ONVM; others use AF_XDP | Accurate background | No evidence is given that anyone needs both in one chain. |
| A mixed chain must copy or track ownership | Accurate | §3 |
| XPM runs both kinds in one chain on an unmodified kernel | Accurate, easy to over-read | §7: standalone AF_XDP applications fall outside the interface. "Native" NFs must be written for XPM. The abstract says this only through "XPM's in-process interface". |
| Permanent mbuf and home pool, no payload copies in user space | Accurate | §3.1. The user-space qualifier is needed and present. |
| ONVM functions rebuilt from unmodified source | Accurate with "compatible" | Four NFs are named. NFs that need ONVM lookup tables are excluded (§3.2, §7). |
| 3.75-4.00 Mpps, comparable to a forwarder without NFs | **Misleading** | See K3 item 1. The numbers recompute (3.935, 3.754, 4.001). |
| Driver copy path lowers this to 3.08 and 1.41 Mpps | Accurate | Table 10. The same 128 B configuration also confirms 2.89 Mpps on 26 December. |
| 6-8% over the faster adapter at 1518 B in all three sessions, order changes at other sizes | **Misleading** | See K3 item 2. The ratios recompute (6.2, 7.5, 7.9%). §6.2 also says the 7.9% becomes 4.9% if the adapter's search had the same resolution. |
| 39-53% more 1518-byte packets than copying | Accurate arithmetic, **misleading upper end and scope** | 38.9% and 53.1% recompute. The 53% comes from one failed trial (0.879% loss) and a 10% back-off from 2.040 to 1.836 Mpps. Without it the gain is 38%. Table 5 shows no gain with real NFs. |
| Separate runtimes cost 1.9x the cycles per packet of a fused adapter | Accurate, but the metric counts polling cores | 21.4 / 11.4 = 1.88. Cycles per second are constant (28.0-28.3 vs 14.9-15.2 billion). The dedicated adapter also uses separate processes and costs 16.5, so "separate runtimes" is not the only cause. |
| Kernel-bypass ONVM is 2.1x faster with one 64-byte NF | Accurate | 6.891 / 3.234 = 2.13. XPM ran its slower classifier here, so this is against the authors' interest. |
| Most observed loss is at the NIC receive queue | Accurate for forwarding | `ingress-figure.csv`: 13 of 56 runs above 0.1%, ratios 1.01-1.17. The follow-up minimum of 0.17 is disclosed. |
| 20 forced failures, every frame accounted for, 92.6 ms | Accurate, slightly loose | Median 92.603 ms, all audits (0, 0). The audit runs at shutdown (§3.4), not "after each" failure while running. |

No sentence is false.

## 5. Numbers I recomputed

| Claim | From data | Agrees |
|---|---|---|
| Redirect-only XPM, 25 Dec: 3.935 / 3.078 / 3.754 / 4.001 | 3.935 / 3.078 / 3.754 / 4.001 | Yes |
| 1518 B lead over the faster adapter: 6.2, 7.5, 7.9% | 6.16, 7.50, 7.88% | Yes |
| Transfer over copy at 1518 B: 39-53% (38% against the higher copy rate) | 38.9, 53.1, 37.8% | Yes |
| Cycles ratio 1.9x | 21,378 / 11,363 = 1.88 | Yes |
| Bypass 2.1x and 1.9x | 2.13 and 1.89. **1.70** against Table 7's 1024 B rate | See W4 |
| Recovery medians 92.6 / 102.7 / 1.88 / 84.0 ms | 92.60 / 102.72 / 1.88 / 84.04 | Yes |
| IRQ model error 29.2% vs constant 28.1% | 29.19 vs 28.07 | Yes |
| 20 Dec replay: XPM 4, 4, 2, 3 and adapter 3, 0, 5, 5 of five | Same | Yes |
| Table 10 rates and copied shares | Same | Yes |

## 6. Strengths

- **S1.** Unusually honest body text. It reports the losing replay, the failed model, unequal search effort, and an unexplained kernel regression.
- **S2.** The ownership protocol is specified well: owner per state, home return, refill-debt bound, grace period, deferred drops, and an explicit NF contract.
- **S3.** The driver copy-path study (Table 10) is the best measurement result. Six outcomes were registered first, one flag was changed, and 256 vs 257 bytes separates the cases cleanly. I confirmed the 128 and 10 watermarks in the Linux 6.8 source.
- **S4.** The same-build copy comparison isolates the handoff properly within XPM.
- **S5.** Headline numbers recompute from the supplied data.

## 7. Weaknesses, most important first

**W1. The motivating scenario shows no benefit (§1, §6.3, Tables 5 and 6).** The first sentence of the introduction describes an ONVM scanner and encryptor feeding a native monitor. On exactly that chain, ownership transfer gives the same capacity as copying at 1518 B, slightly less at 64 B, and cycle changes below 0.3%. AES limits the chain to 21.5 kpps at 1518 B, about 190 times below the forwarding rates. The adapters were not run on it. The paper therefore has no evidence that zero-copy crossing, or XPM over an adapter, helps any chain that does real work. The abstract does not say this.

**W2. The adapter gives the same capability for less, and its baseline is not reconciled with Table 7 (§6.2, §6.4).** The fused adapter runs the same four functions with zero copy, similar rates, and 1.9 times fewer polling cycles. The remaining arguments for XPM are weak.
   - Control over the XDP program is not unique. The DPDK 20.11 guide already documents `xdp_prog` and `shared_umem` for the AF_XDP PMD. §8 credits these to 25.11, which overstates the gap.
   - The adapters (3.55-3.65 at 64 B, 3.65-3.68 at 1024 B) are ONVM over the repaired PMD with two or four processes. Table 7 reports ONVM over that same PMD with four NFs at 4.04 and 4.29 Mpps one to two days later, 11-18% higher. That is also above XPM's best mixed rates at those sizes (3.94 and 3.75). The mixed-chain layout puts the interrupts on CPU 23, on another NUMA node, and crosses ports. The paper does not discuss this gap, so I cannot tell whether the adapters were held back by the layout.
   - The dedicated adapter's 2.862 Mpps at 1518 B in Table 3 is 16-19% below its 3.43 and 3.54 Mpps in the two earlier sessions (`adapter-session-trials.csv`). The paper explains XPM's own low 64 B outlier and does not mention this one.

**W3. The headline comparisons are chosen or unmatched (abstract, Tables 4, 7, 8).** See the two K3 items. Also:
   - Every FLASH and ONVM comparison in Table 7 runs XPM with the classifier against a redirect-only baseline. The authors have a redirect-only program and state that they did not run it. This is a short experiment, and without it the 10-29% deficits have no explanation.
   - The 128 B lead (+30 to +37%) is the largest one, and it sits inside the driver copy regime. The flag was never changed for the adapters, so the lead may only show how each system's transmit batching triggers that path.

**W4. The same configuration gives different rates, and the ranking depends on a kernel patch level (§6.4, Tables 7, 10, 12).**
   - On 64 B with one ONVM NF, XPM fell from 4.21 to 3.234 Mpps between kernels 6.8.0-138 and -149 (-23%). The baseline fell from 4.00 to 3.858 (-4%). The order reversed. The cause is unknown, yet Figure 6, Figure 7's calibration, and a cache result still come from the older period.
   - XPM with one ONVM NF at 1024 B is 2.911 Mpps in the kernel-bypass paragraph and 3.234 Mpps in Table 7 on the same page. The difference is one failed trial (0.372% loss) and a 10% back-off. It changes the reported 1.9x to 1.7x. The text does not connect the two.
   - Redirect-only XPM at 128 B is 3.20, 2.19, 3.08, and 2.89 Mpps in four sessions. This spread is wider than most claimed effects.
   - The confirmation rule turns one bad trial into a 5-10% change in the reported capacity. The paper needs a rate estimator with uncertainty, not a pass or fail floor.

**W5. "Heterogeneous" is narrower than the title suggests (§3.6, §7).** A native NF is an in-process function on XPM's holder interface. No existing AF_XDP program, FLASH NF, or CNDP application can join a chain. An (address, length) function is also easy to call from an mbuf, which is what the adapter does. In addition, native NFs share the manager's process, so a native NF crash takes down both runtimes. The paper lists a failed manager as outside the fault model but does not state this consequence.

**W6. The model adds little (§4, §6.6, Table 13).** The IRQ model does worse than a constant on its held-out set and worse than repeating the archived rate on the first set. The one good IRQ match, 2.41 predicted against 2.32 measured, is a match to a control the paper itself calls low. Against the 2.81-3.01 Mpps that the same chain gives elsewhere, the prediction is 14-20% too low. The paper does not connect these two statements. The knee experiment mostly recovers the work that was imposed, as the authors say.

**W7. Recovery tests are light (§6.7).** The kill rates of 0.5-1.0 Mpps are at most about a third of the chain's capacity. All runs use 64 B frames, none use A2O, and none use a service with several instances. The 22-fold improvement comes mainly from removing one-second sleeps in the ONVM library. The local fixture (5,000 attempts, 4,741 kills) tests a model of the manager's recovery, not the manager.

**W8. Coexistence weakens the case for AF_XDP (§6.3, Appendix C).** An idle XPM costs TCP 20-37% of its goodput. Under overload TCP gets 0.18-42 Mbps. No point below XPM's capacity was measured. §2 already accepts that the direct mlx5 PMD keeps the Linux driver bound. The remaining argument, hosts that already depend on XDP programs, has no supporting evidence.

**W9. The driver behaviour is not credited.** The mlx5 inline path below 256 bytes is described in the kernel commit that introduced it, and a public xdp-newbies thread reports odd AF_XDP transmit rates by packet size on mlx5. I saw both only as search excerpts. The paper should cite this and keep credit for the quantified effect. It should also explain why 64 B frames, which are eligible for the same path, copy only about 9% and show no dip. The data file has those runs and Table 10 omits them.

## 8. Desk checks

| Check | Result |
|---|---|
| D1 Length | Pass. Technical content ends on page 20. References are on pages 21-22. The appendix is on pages 23-25, which the call allows. |
| D2 Anonymity | Pass on the PDF text. Risk: build hashes such as 99941851 could be searched if the repository is public. I did not search for them. |
| D3 AI disclosure | Pass (§5). |
| D4 References | Pass on the ones I checked: [3], [5], [27], [28], [34]. The date in the [28] sentence should be corrected (W2). |
| D5 Release declaration | **Incomplete.** §5 says what the "planned" package includes and not where it will be hosted. |
| D6, D7 | Cannot be judged from the PDF. |

## 9. Questions for the authors

1. What does Table 7 look like with redirect-only XPM?
2. Why do the adapters run 10-15% below ONVM over the same PMD with four NFs? What do they reach with the standalone CPU and IRQ layout?
3. What does xdpsock confirm with the 0.5% bracket used for XPM, in the same session, on two ports?
4. Is there any chain with non-trivial NFs where transfer beats copying, or XPM beats the adapter? Where is the crossover in NF cost?
5. With the driver flag disabled for every system, does the 128 B lead remain?
6. What changed between kernels -138 and -149 for XPM and not for the PMD baseline?
7. What happens to ONVM NFs and their frames when a native NF crashes?

## 10. Fixes most likely to raise the score

1. **Abstract (removes the K3 cap).** State that the range is for ONVM to native and give the A2O figure. Replace the xdpsock comparison with its bracket (3.84-4.29), or compare with FLASH and ONVM over AF_XDP. Say that a fixed-rate replay at 1518 B favoured the adapter. Give 38-53% and add that the scan, encrypt, and monitor chain gains no capacity.
2. **Run a chain with moderate NF cost** in copy, transfer, and both adapters, sweeping per-packet work. This would raise C1 and C4 and would give the model something useful to predict.
3. **Run redirect-only XPM in Table 7**, and run the adapters in the standalone layout.
4. **Use one search rule** with the same resolution for every system, and report capacity with uncertainty across sessions.
5. **Test recovery near capacity**, in the A2O direction and at 1518 B, and state what a native NF crash does.
6. **Reorganise §6 by question** instead of by campaign date, and reconcile 2.911 with 3.234 Mpps.

## 11. Recommendation

Weak reject. The mechanism is sound and the reporting in the body is better than usual. In discussion I could not defend the paper against "your own motivating workload gains nothing, and a simpler adapter does the same with half the cores". A version with a workload where the design matters, matched baselines, and a corrected abstract would be borderline or better.
