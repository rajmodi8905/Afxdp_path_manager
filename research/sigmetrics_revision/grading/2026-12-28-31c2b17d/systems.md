# Review: XPM: Zero-Copy Interoperability for Heterogeneous Network Function Chains

Reviewer role: systems and networking (NFV, DPDK, AF_XDP, XDP, NIC drivers).
Rubric 1.0. Paper commit 31c2b17d. I did not write or edit any part of the paper.
Confidence: 4 of 5. I read all 28 pages, recomputed the numbers listed below from `data/`, and checked prior work on the web.

## Summary

XPM is a single manager that owns two AF_XDP sockets over one UMEM, pins one DPDK mbuf to every frame, and passes frames between OpenNetVM (ONVM) secondary processes and native functions that run as threads inside the manager.
It adds owner tags and a grace period so that the frames of a killed ONVM process can be reclaimed.
The evaluation on one host finds that XPM is not faster than simpler designs, that one interrupt core limits forwarding, and that a known mlx5 transmit copy path cuts capacity for frames of 128 to 256 B.

## Scores

Scores were set per criterion before the total was computed.

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem | 2.5 | The motivating chain shows no benefit (Table 6), and the adapters were not run on it (§6.2). Native AF_XDP code must be ported to XPM's own interface (§2). The gain appears only for pure forwarding at large frames (Table 4) |
| C2 Novelty | 2.5 | Shared UMEM, per-frame headers and home-pool return exist in CNDP (§8). The adapter already hosts the same unmodified ONVM NFs. New parts are the owner-tag recovery and the persistence analysis of a known driver path |
| C3 Design | 3.0 | Clear ownership states, guard and fault model (§3.2 to §3.4). 20 kill trials at 0.5 to 1.0 Mpps balance at shutdown (Table 11). No overload kill, no proof, and a native crash stops everything |
| C4 Evaluation | 2.5 | The one-kind comparison is unmatched and reversed order between campaigns with no known cause (§6.4). One configuration varies by up to 2.2x between sessions (Table 17). Counters that weaken the copy-path claim at 128 B are not reported |
| C5 Modelling | 3.0 | The flag and the one-byte change are a real causal intervention (Table 7). Equation 3 is post hoc with 4 informative cells. The interrupt model fails its registered test (Table 13) |
| C6 Presentation | 3.0 | An expert can follow it and limits are stated. The reader must combine several sessions, two kernels, two XDP programs and three search rules (Table 1, Appendix J) |
| C7 Reproducibility | 3.0 | Trial-level data regenerate the December 25 to 27 results, and negative results are reported. The artifact is only "planned" (§5), and several tables have summary values only |

## Caps

**K3 applies.** Abstract: for "frames of 128 to 256 bytes", the backlog "grows to a port's whole buffer pool, so the slow state lasts as long as the load does". The omitted conditions are the frame size and the system.

- The pool evidence is from 192 B only. The authors' own script asserts this (`copy_path_model.py`, function `backlog`). There is no RTT data for overloaded trials at 128 or 256 B.
- At 128 B the signature is missing. The send queue is full 0.23 to 0.93 times per 100 frames, against 21 to 60 at 192 and 256 B. The script computes the 128-byte value, and the paper gives only the other two. A full send queue is the paper's argument for where the backlog sits.
- At 128 B the copying stops under load. At 3.216 Mpps offered, above the 3.01 Mpps saturated copying rate and the 3.12 of Equation 3, one 30 s trial copies 4.0 million frames (4.2%) and loses 0.002%. All ten trials between 3.19 and 3.28 Mpps copy 3 to 22% of frames and lose less than 2%.
- In `xdpsock` at 256 B and 3.0 Mpps, two of three trials copy about 0.11 million frames and find the send queue full 84,000 to 96,000 times. They lose 0.018% and 0.000%. The offered load was almost twice the copying rate. The paper reports only the third trial.
- §6.3.1 says that the load was never lowered within a trial. The abstract does not.

I hold this cap narrowly. At 192 and 256 B, XPM trials above the slow rate do stay in the copying state for the whole 5 to 10 s trial, and the 62% figure is correct. The problem is the extension to all sizes and to "as long as the load does", which is the claimed new insight.

K1, K2, K4 and K5 do not apply. The missing baselines (a mixed chain over the direct mlx5 driver, and adapters on the real chain) are stated in the paper.

Weighted total 2.7. Total after K3: 2.5, weak reject.

## Abstract, sentence by sentence

| Claim | Verdict | Evidence |
|---|---|---|
| Two kinds of NF use different descriptors and pools, so a mixed chain must copy or track ownership | Accurate | §2. The adapter avoids both problems by using one runtime |
| Compatible ONVM NFs, rebuilt from unmodified source, share buffers with native NFs written to XPM's interface, on a stock kernel | Accurate | §3. "Compatible" excludes NFs that use ONVM lookup tables, and four NFs are named |
| Binds each buffer, transfers ownership, reclaims a failed NF's buffers | Accurate | §3.2, §3.4 |
| The kernel's XDP path limits the rate when NFs only forward | Incomplete | The limit is one core that serves the interrupts of both ports. A second interrupt core lifts the slower classifier to 4.26 Mpps confirmed at 64 B (§6.3.2), above the redirect program's 3.94 confirmed and 4.13 saturated |
| Redirect-only raises it by about 35%, to 4.14 Mpps under overload | Accurate, thin | Recomputed +34%, +35%, +37% at 64, 1024, 1518 B. At 128 B it is -2%. Each redirect cell has two 5 s trials from one session |
| The driver copies frames of 128 to 256 B, costing up to 62% | Accurate | 1.560 against 4.141 Mpps. One host and BlueField-2 |
| The backlog fills a port's pool, so the slow state lasts as long as the load | **Misleading** | See K3 |
| Disabling the copying avoids it | Accurate | Table 7. The cost of the flag at 64, 1024 and 1518 B near capacity was not measured |
| Transfer carries 38 to 39% more 1518-byte packets with the classifier | Accurate | 2.902/2.089 = 1.389. 2.811/2.040 = 1.378, where 2.040 is a copying rate that failed one of five trials. The gain at 512 B is 5 to 18% |
| No more when encryption limits the chain | Accurate | Table 6 |
| An adapter uses about half the cycles per packet | Accurate for the fused adapter | 11.4 against 21.4 thousand. The dedicated adapter uses 77%. The metric counts polling cores |
| Neither design leads at every size and session | Accurate | Table 3 |
| XPM with the classifier is 10 to 29% slower than FLASH and ONVM over AF_XDP, with an earlier reversal | Accurate, unmatched | Recomputed -10.3 to -28.6%. The baselines run a redirect program |
| ONVM over the direct driver is about twice as fast as XPM | Accurate, incomplete | 2.13x and 1.89x for one NF against the classifier. 1.70x against the 1024-byte rate of Table 9 |
| 20 trials, every buffer accounted for, median gap 92.6 ms | Accurate | Recomputed 92.603 ms. The audit runs at shutdown, and the median pools a 50 to 65 ms group with an 85 to 103 ms group |

I call no sentence false.

## Numbers recomputed

1. Saturated rates of Table 2, and the program gain of 1.337, 1.355 and 1.371 at 64, 1024 and 1518 B. They match.
2. Loss of capacity at 256 B: 62.3%. It matches.
3. Transfer against copying at 1518 B: 1.389, 1.531 and 1.378 against 2.040 Mpps. They match.
4. Table 9: -10.3, -12.5, -16.2, -26.7, -20.0 and -28.6%. They match.
5. Cycles at 1.312 Mpps: 16,454, 11,363, 21,378 and 21,547. They match. Rate times cycles is constant for XPM at 28.0 to 28.3 billion per second across sizes, so the metric counts cores.
6. Recovery: 20 trials, median 92.603 ms, range 50.8 to 103.5 ms, no unaccounted frames. They match.
7. Rate times p99 RTT at 192 B: 32,819 to 33,098 against 32,768. They match, for 192 B only.
8. Figure 6: 13 of 56 runs above the limit, ratios 1.01 to 1.17. They match.
9. `copy_path_model.py` reproduces the 3.7% maximum error.

## Strengths

1. The paper is unusually candid. It reports the reversal against ONVM over AF_XDP, the failed interrupt model, the lead of the direct driver, and the cost of its own design.
2. The driver-flag and 256 against 257-byte experiments are a clean causal test, and the pool-times-delay match at 192 B is elegant.
3. The ownership protocol is described precisely. It covers a hard case, private frames of a killed DPDK secondary, that the stock ONVM manager does not handle.
4. The numbers I checked match the released data.

## Weaknesses, most important first

1. **The need for XPM is not shown, and the paper's own scenario argues against it (§1, §2, §6.2, Table 6).** The introduction wants an ONVM scanner and encryptor to feed a native AF_XDP monitor "without rewriting them". Both ONVM NFs run unmodified in the adapter too. The native monitor must be ported in both designs, to mbufs or to XPM's in-process interface. Standalone AF_XDP applications and FLASH NFs cannot join. On this chain, transfer gives no gain, and at 1518 B it carries 21.5 kpps, or 0.26 Gb/s. A plain copy is enough there. The adapters were not run on this chain, so the one realistic workload lacks the strongest alternative.

2. **The claimed advantage over the adapter is not measured (§6.1, §6.6).** Recovery is the remaining reason to choose XPM. The paper killed no adapter NF and no stock ONVM NF, and says that the same protocol could be added to an adapter. XPM is also worse for native faults, because a native crash stops the manager and both chains. All kills are at 0.5 or 1.0 Mpps and 64 B. A kill near capacity is the case where missing frames would hurt.

3. **The one-kind comparison is unmatched and unstable (§6.4, Table 9).** XPM runs its slow classifier while both baselines run a redirect program. The authors have a redirect program that is 35% faster and did not run it here. The order against ONVM over AF_XDP reversed within two weeks. XPM's one-NF rate fell from 4.21 to 3.234 Mpps, while the baseline, inferred from the reported ratios, stayed near 3.9 to 4.3 Mpps. The mixed chain fell from about 3.80 to 3.06 Mpps. The cause is unknown. A kernel A/B on one day would show whether the new kernel, the classifier or XPM is responsible. Until then, the main XPM rates may describe a regression.

4. **The copy-path explanation is over-generalised and partly contradicted by the paper's data (§4, §6.3.1, Equation 3).** Beyond the K3 points, the constant of 160 ns per line is attributed to the NIC without a measurement. The cited GitHub report [15] shows a ConnectX-6 at about 7.8 Mpps for 256 B in a transmit-only test with this path on, five times XPM's 1.56 Mpps. The paper cites that report and does not discuss the gap. The paper's own `xdpsock` saturates at up to 4.15 Mpps at 128 B, where Equation 3 allows 3.12. The effect may depend on BlueField-2, the translated IOMMU, or XPM. Related work also omits a 2023 IEEE NFV-SDN paper that measures AF_XDP on mlx5 (Mostafa, Chilingaryan and Kopmann, doi 10.1109/NFV-SDN59219.2023.10329590). Its public artifact has a patch that disables the same inlining.

5. **"The kernel path sets the rate" depends on one placement choice (§6.3.2, Table 8).** One core serves the receive interrupt of one port and the transmit interrupt of the other. Splitting them raises the 64-byte classifier rate by 41 to 52%, more than the redirect program does. The gain is 21% at 1024 B and 4% at 128 B. This is not explained, and it conflicts with "the limit is per packet and not per byte". The adapters and the redirect program were not run in the split layout. The four-NF ONVM chain on the same kernel path delivers 4.6 Mpps, 10% above XPM, so 4.14 Mpps is not the ceiling of that path.

6. **Variation between sessions exceeds most effects.** The same redirect chain at 64 B confirms 3.62, 1.76 and 3.94 Mpps. The same classifier chain at 64 B confirms 2.32 to 3.01 Mpps on the later kernel and 3.65 on the earlier one. The 128-byte control in Table 8 loses 0.7, 2.4 and 13.4% at the same load. Table 2's overload comparison rests on two 5 s trials per cell, at different offered rates for XPM and the adapters.

7. **Relevant latency results are in the archive but not in the paper.** At the common loads of §6.1, p99 RTT is the same for XPM and the fused adapter (150.0 against 149.1 us at 1518 B, 136.3 against 134.9 at 64 B). XPM therefore gains no latency for 1.9 times the cycles. For one NF at 64 B, stock ONVM has 15.9 us against 35.5 us for XPM. The paper reports the rate gap only.

8. **The copying baseline looks slow (§6.2).** The copying crossing saturates at 1.94 Mpps, or 2.9 GB/s, on one core. That is low for a plain copy on this processor. The paper should say what the time is spent on, because the 38 to 39% claim depends on it.

9. **Scope.** One host, one NIC family, one queue, software AES without hardware instructions, and no workload between forwarding and encryption.

## Questions for the authors

1. What does XPM do for the operator in §1 that the fused adapter plus a kill check in the ONVM manager would not?
2. Why was redirect-only XPM not run in Table 9?
3. Does the drop of §6.4 follow the kernel build? Have you booted the earlier kernel again?
4. Why is the send queue almost never full at 128 B in overload, if it is the bottleneck?
5. How did `xdpsock` leave the copying state at 256 B and 3.0 Mpps in two of three trials?
6. Why is your 256-byte copying rate five times lower than the one in [15]?
7. What does `xdp_tx_mpwqe off` cost at 64 and 1024 B near capacity? In [15] it raises the 64-byte rate.
8. What happens when an ONVM NF is killed at 95% of capacity, or two NFs are killed together?

## Desk checks

| Check | Result |
|---|---|
| D1 | Pass. The technical text ends on page 20. Appendices C, D, H and K add results, and the call allows appendices only to support technical correctness |
| D2 | Pass. I found no names or identifying links, and the PDF metadata is anonymous |
| D3 | Pass. §5 discloses AI use |
| D4 | Pass for what I checked. 16 DOIs and reference [15] resolve to the stated works |
| D5 | Fail in the PDF. §5 lists a "planned" package and gives no place of release |
| D6, D7 | Cannot be judged from the PDF |

## Fixes most likely to raise the score

1. Run the fused and dedicated adapters on the scan, encrypt and monitor chain, and add one NF mix between forwarding and AES. (C1, C4)
2. Kill NFs in the adapter and in stock ONVM under the same load, and kill XPM NFs near capacity. (C1, C2, C3)
3. Run redirect-only XPM in Table 9, and settle the kernel question with a same-day A/B. (C4)
4. Limit the persistence claim to 192 and 256 B in XPM. Report the 128-byte and `xdpsock` counters. Then test it: step the load down within a trial and sample the queues and the pool. (removes K3, C5)
5. Repeat the main comparison with two interrupt cores for every system. (C4)
6. Report the latency results that are already in the archive, and cite the NFV-SDN 2023 paper. (C2, C7)
