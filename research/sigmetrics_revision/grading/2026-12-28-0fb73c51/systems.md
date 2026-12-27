# Review: XPM: Zero-Copy Interoperability for Heterogeneous Network Function Chains

Reviewer role: systems and networking. Paper commit: 0fb73c51. Rubric 1.0. I wrote no part of this paper.
Confidence: 4. I read all 28 pages including the appendices, looked at the figures, and recomputed the numbers listed at the end from `data/`.

## Summary

XPM is a user-space manager that owns the AF_XDP sockets of two mlx5 ports, gives every UMEM frame a permanent DPDK mbuf, and passes frames without a user-space payload copy between OpenNetVM (ONVM) secondary processes and native functions that run as threads inside the manager.
It adds an ownership protocol with home-pool return and owner-tag recovery for killed ONVM NFs, and a measurement study of what limits such a chain, including a known mlx5 transmit-copy path that XPM shows can persist and set the loss-limited rate.
The paper is unusually candid: XPM does not beat a simpler ONVM adapter in general, uses about twice its CPU, gives no gain on the motivating scan-encrypt-monitor chain, and is slower than FLASH and ONVM on chains of one kind in the latest sessions.

## Scores

| | Score | Evidence |
|---|---|---|
| C1 Problem | 2.5 | Need is argued by one hypothetical operator (§1) and no user or deployment is cited. The motivating chain shows no gain (Table 6). The benefit appears only for forwarding NFs (Table 4). Native functions must be ported to XPM's own interface (§2, §7), so the "no rewriting" argument covers one side only |
| C2 Novelty | 2.5 | The combination (permanent mbufs for ONVM secondaries, in-process native holders, owner-tag recovery) is new. The parts are in CNDP, the DPDK AF_XDP PMD and ONVM (§8). The adapter already runs the same mixed chain, and §6.1 says the recovery protocol "could be added to an adapter". The driver copy path and its workaround were reported in 2022 [15] |
| C3 Design | 3.5 | Precise states, guard and grace-period protocol (§3.2-3.4), CAS-checked validation builds, 20 hardware kills with balanced audits, 5,000 fixture attempts (§6.6). Kills are at 64 B and 0.5-1.0 Mpps only, never in overload or in the persistent copy state, and the fixture uses a model of the manager's recovery |
| C4 Evaluation | 2.5 | Claims recompute and gaps are disclosed. But the one-kind comparison is unmatched in XDP program and its order reversed between campaigns (Table 9, §6.4), the dedicated adapter is 12-15% below an equivalent 4-NF ONVM chain with no comment (Tables 2 and 9), and the adapters were run neither on the motivating chain nor in a failure test |
| C5 Modelling | 3.0 | The copy path is confirmed by a registered intervention (Table 7), and Eq. 3 fits 77 saturated trials within 3.7%, but after the fact and with only four informative points. Eq. 1 with measured low-load demands is wrong by 1.6-7.5x, and the IRQ model does not reliably beat a constant (Table 13) |
| C6 Presentation | 3.0 | Careful prose, Table 1 helps. The abstract carries about 15 numbers. The reader must track five campaigns, two kernels, two XDP programs, three search rules, and two rates for the same chain on the same day (Tables 2, 4, 17) |
| C7 Reproducibility | 3.5 | Negative results, failed predictions and failed groups are reported. The supplied CSVs reproduce the 25-27 December tables. The artifact is "planned", with no location, and the trial data I had do not cover the 12-16 December campaigns. Some measured results that disfavour XPM are not in the text (W7) |

Weighted total 2.8. **Weak reject.**

## Caps

None.

- **K2, K3:** I checked every abstract sentence (below). None is false, and none is materially misleading without a condition.
- **K4:** The strongest missing baseline is a mixed chain over the mlx5 PMD. §6.4 says it was not built and "could outperform every mixed chain we measured".
- **K5:** No criterion is at or below 2.0.

## Abstract, sentence by sentence

| Sentence (short) | Verdict | Evidence |
|---|---|---|
| Operators may want to combine two kinds | Accurate as "may" | No evidence of demand anywhere in the paper |
| ONVM / AF_XDP / different descriptors | Accurate | §2 |
| A chain that keeps both must copy or track ownership | Accurate | The adapter avoids this by not keeping both |
| XPM lets compatible ONVM NFs, rebuilt from unmodified source, share buffers with native NFs written to its in-process interface | Accurate | "Compatible" is narrow: four example NFs, no lookup tables (§3.2) |
| Binds, transfers, reclaims | Accurate | §3 |
| One host, one queue per port, one core for both interrupts | Accurate | It omits that this core is on another NUMA node than the rest of the datapath (§5), which I think matters (W2) |
| Most loss occurs at the NIC receive queue | Accurate | 13 of 13 runs at ratio 1.01-1.17. These used the classifier on the older kernel. The later set has a median of 1.00 and a minimum of 0.17 |
| Saturates at 4.11-4.15 Mpps at 64 B and from 384 to 1518 B | Accurate, incomplete | Medians of two 5 s trials per size. 128 B is silently absent: it saturates at 3.01 Mpps, 27% lower |
| 192 and 256 B meet a second limit; copying; up to 62% | Accurate | 1.560 against 4.141 Mpps is 62.3% |
| Disabling the copying avoids the loss | Accurate for 128-256 B | Side effects of the flag are not discussed (W6) |
| Sharing pays off only in some chains | Accurate | |
| At least 38% more 1518 B packets than copying, no more with encryption | Accurate | 2.902/2.089 = 1.389 and 2.811/2.040 = 1.378. Classifier program only, which the abstract does not say. The omission does not flatter XPM |
| An adapter uses about half the cycles; neither leads everywhere | Accurate | True of the fused adapter (11.4 against 21.4 kcycles). The dedicated one uses 77% |
| 10-12% slower than FLASH, 16-29% slower than ONVM over AF_XDP, 3-6% faster earlier | Accurate | Recomputed -10.3, -12.5, -16.2, -20.0, -26.7, -28.6%. It does not say that the earlier campaign ran on another kernel build. The 3-6% is not checkable from the data I had |
| ONVM over the NIC's DPDK driver is 1.7-2.1x | Accurate | 2.13 at 64 B; 1.89, or 1.70 against the failed rate, at 1024 B |
| 20 trials, every buffer, 92.6 ms | Accurate | Median 92.603, range 50.8-103.5 ms, zero unaccounted and overcounted frames |

## Strengths

1. **Honesty.** The abstract states where XPM loses. Failed registered predictions stay in the paper (Table 13). Sessions that disagree are shown (Table 3).
2. **The driver finding is useful to practitioners.** It is well supported by the one-byte change from 256 to 257 B, the flag, the copied share (99.9-100% in overload against at most 8% near the limit), and rate times p99 RTT landing on the 32,768-frame pool. The lesson that a loss-limited rate can measure a slow state is worth publishing.
3. **The ownership protocol is described precisely,** including grace periods, the burst record that covers untagged frames, and the drop-path leak that the authors found and fixed.
4. **The numbers check out.** Everything I recomputed matches the text.

## Weaknesses, most important first

**W1. The case for XPM over the adapter is not demonstrated.**
The native side must be written to XPM's in-process interface. Existing AF_XDP programs do not run (§2, §7). So an operator ports the native functions either to XPM or to mbufs. The adapter then gives similar loss-limited rates with half the cycles and equal p99 (§6.1). What is left is supervised recovery, and there:
- The absence of recovery in stock ONVM is established by reading source. No adapter NF was killed (§6.1).
- §6.1 says the same protocol could be added to an adapter.
- XPM is worse for native faults, because a native crash stops the manager and both chains (§7).
- Most of the outage improvement, from 2.073 s to 92.6 ms, comes from replacing one-second sleeps in the ONVM library. Reclamation takes 1.8-1.9 ms in both builds (§6.6).

**W2. The chain is measured in a layout that the authors know is the bottleneck.**
Both ports' interrupts share CPU 23, on NUMA node 2, while the datapath and the NIC-local CPUs are on node 3 (§5, Appendix I).
- Giving the transmit interrupt its own core raises the 64 B classifier rate to 4.26 Mpps, 41-52% above other sessions (§6.3.2). That is more than redirect-only XPM reaches in the shared layout.
- Neither XPM redirect nor any adapter was run in the split layout, so the ranking in Tables 2 and 3 may not hold in the layout an operator would choose.
- No test gives the interrupts a dedicated core on the NIC's node. CPU 22 should also be on node 2 (eight cores per node), and the other test shares the poller's core.
- The copy cost of 160 ns per cache line is attributed to reading payload from memory (§6.3.1). An off-node interrupt core makes exactly that slow, so the 62% may be partly a placement effect. The paper does not mention NUMA there.

**W3. "The kernel path sets the rate, not the shared buffers" (§1, §9) is stronger than the evidence.**
With the same classifier, kernel and 64 B frames, my medians of XPM's saturated rate are 3.87 Mpps (one native NF), 3.41 (one ONVM NF), 3.37 (four ONVM NFs) and 3.08 (mixed). The chain and its layout therefore move the "kernel" limit by about 25%. ONVM over AF_XDP saturates near 4.6 Mpps, 10% above redirect-only XPM. The text says that these chains place interrupts differently, but does not separate placement from XPM's own cost.

**W4. The adapter baseline disagrees with an equivalent configuration.**
The dedicated adapter runs four forwarding functions as four ONVM processes over the repaired PMD. That is functionally the 4-NF ONVM chain of Table 9.

| | Dedicated adapter (25 Dec) | 4 ONVM NFs, same PMD (26-27 Dec) | Difference |
|---|---|---|---|
| PDR, 64 B | 3.551 | 4.042 | -12% |
| PDR, 1024 B | 3.684 | 4.287 | -14% |
| Saturated, 64 B | 3.91 | 4.58 | -15% |
| Saturated, 1024 B | 3.91 | 4.60 | -15% |

This gap is two to three times XPM's 5-6% saturated lead over that adapter. The paper compares each of them with XPM but never with each other. §6.4 says only that the one-kind chains place interrupts and workers differently, and not whether they cross ports. The sessions also differ. If the cause is the two-port, one-core layout, W2 applies. If it is the adapter, the baseline is weak.

**W5. The one-kind comparison cannot be interpreted.**
XPM runs its classifier and both baselines run a redirect program (Table 9). In mixed chains the classifier alone costs 26%, as large as most of the reported gaps. The redirect-only control is one configuration change and was not run. The order against ONVM reversed after a kernel update in which XPM lost 23% (4.21 to 3.234 Mpps), and the cause is not known (§6.4). FLASH, a system for chains, is compared with one NF only. A reader learns that XPM is somewhere between 6% faster and 29% slower.

**W6. The evaluation does not cover the regime where the design should matter.**
- Transfer beats copying only if every NF needs less than about 500 ns per packet (§6.2). No realistic NF in that range is measured.
- The motivating chain uses software AES at over 40 us per packet and carries 21.5 kpps, about 0.26 Gb/s, on a 100 GbE port. It could not have shown a difference.
- The adapters were not run on it.
- Almost everything is O2A. A2O, half of the claimed capability, has one size on the old kernel, 18% below O2A, with no explanation. All mixed failure trials are O2A.
- The flag that disables copying is presented as a remedy. In `egress-inline-trials.csv`, at a fixed 3.0 Mpps with the flag off, 7 of 18 XPM trials exceed 0.1% loss, with at least one at every size tested. With the flag on, at the four sizes that do not collapse, 2 of 12 do. This is not significant, but the paper should report it, and measure PDR with the flag off at 64 B and above 256 B.

**W7. Some measured results that disfavour XPM are not in the text.**
`compact-review-points.csv` holds a common-load comparison of one ONVM NF under XPM and under stock ONVM on the mlx5 PMD. XPM's p99 RTT is 35.5 against 15.9 us at 64 B, and 34.5 against 17.8 us at 1024 B, with about 32% more cycles per packet (more cores poll). §6.4 gives only the throughput ratio. I do not think this is concealment, since the headline result there is already worse for XPM, but it belongs in the paper.

**W8. The modelling is mostly diagnosis.**
Eq. 1 with low-load demands is off by 1.6-7.5x, and with 90%-load demands it gives a bound of 10.28 against 3.88 Mpps. The IRQ model has an error of 29.2% against 28.1% for a constant on the held-out set, and the ranking on the first set depends on the session (Appendix B). H3 mainly recovers a delay that the authors injected. Eq. 3 is the good part, but of its four informative points one (classifier, 256 B) repeats the calibration condition with another program, and the constant 160 ns is unexplained.

**W9. Absolute rates look low and one reference looks misconfigured.**
A plain xdpsock forwarder confirms 3.76 Mpps here. The driver commit the paper cites [1] reports 6.4 Mpps for single-ring XDP_REDIRECT on older hardware. That is a different path, but the gap deserves a comment, given one off-node core for all interrupts and translated DMA. The DPDK 24.11 PMD at about 1 Mpps (Appendix L) suggests that busy polling was not set up as the DPDK guide advises (`napi_defer_hard_irqs`, `gro_flush_timeout`). The paper does not say. Either fix this reference or remove it.

## Consistency of the same configuration across sections

| Configuration | Rates reported (Mpps) | Explained? |
|---|---|---|
| XPM classifier, O2A, 128 B, 19 Dec | 2.417 (T17), 2.953 (T4), 2.943 (§6.3.2) | No, stated as unexplained (App. J) |
| XPM classifier, O2A, 1518 B, 25 Dec | 2.624 (T2), 2.811 (T4) | Yes, search back-off |
| XPM classifier, O2A, 64 B, 19 Dec | 2.320 (§6.3.2), 2.805 (T4), 2.930 (T17) | No |
| XPM redirect, O2A, 64 B | 3.62, 1.76, 3.94 (T3) | Partly, one failed 5 s trial |
| XPM, 1 ONVM NF, 64 B | 4.21 (14-15 Dec), 3.234 (25-27 Dec) | No |
| 4 ONVM forwarders over the repaired PMD, 64 B | 3.551 (T2), 4.042 (T9) | Not compared; placement differs (§6.4) |

Same-day spreads of 18-21% are larger than most effects the paper ranks, apart from the 1518 B copy result and the driver copy path.

## Questions for the authors

1. What are the rates of XPM redirect and both adapters with split interrupts, and with one dedicated interrupt core on NUMA node 3?
2. What is c (the time per copied cache line) when the interrupt core is on the NIC's node? Copying at the crossing gives 5% more at 256 B in overload. Is that because the payload is then in a nearby cache?
3. Why is the dedicated adapter 15% below the 4-NF ONVM chain over the same PMD?
4. What happens when an NF is killed inside a ring operation, after the producer or consumer head moves and before the tail does? Which rings have several producers?
5. How many packets are lost per failure? Does recovery work at 90% of PDR, in overload, and while the driver is in its copying state?
6. Which existing AF_XDP functions have been ported to the native interface, and how much code changed compared with a port to mbufs?
7. Zero-copy FLASH chains need FLASH's own kernel, according to its repository. Which kernel did the FLASH runs use? If stock-kernel operation is an advantage of XPM, say so and test a FLASH chain.

## Desk checks

| Check | Result |
|---|---|
| D1 | Pass. Technical content ends on page 20. The call says appendices may only support the correctness of claims in the body, and Appendices C, D and L read as extra results |
| D2 | Pass. The build hash 99941851 in Appendix A would identify the authors if the repository is public |
| D3 | Pass (§5) |
| D4 | Pass. 17 of 17 DOIs resolve to the cited work, and the seven documentation links I tried exist. [1] and [15] support their sentences |
| D5 | Fail in the PDF. §5 lists what a "planned" package will contain and does not say where it will be hosted. It may be declared in the submission form |
| D6, D7 | Cannot be judged from the PDF |

## Fixes most likely to raise the score

1. **Run redirect-only XPM on the chains of Table 9** (C4). One configuration change that removes the main confound.
2. **Repeat the adapter comparison with split interrupts and a node-local interrupt core,** and explain the gap to the 4-NF ONVM chain (C4, C5).
3. **Kill an NF in the adapter and in stock ONVM,** and show leaked buffers and the outage beside XPM's (C1, C2). This is the one capability that separates XPM from the adapter, and it is currently asserted.
4. **Use a motivating chain with NFs of 100-500 ns per packet,** for example a NAT, a firewall or AES-NI encryption, with the adapters included (C1, C4).
5. **Explain the 160 ns per line** by moving the interrupt core between nodes. A causal account would lift C5.
6. **Lead with one message.** The driver-state finding and its measurement lesson are stronger than the interoperability claim. Cut the abstract to four or five numbers (C6).

## Recomputed from `data/`

| Quantity | Paper | Recomputed |
|---|---|---|
| Saturated trials behind Fig. 5 | 77, R = 4.14 / 3.06, c = 160 ns | 77, 4.141 / 3.057, 160.3 ns |
| Largest Eq. 3 error | 3.7% | 3.7% (redirect, 128 B) |
| Copy-path capacity loss | 62% | 62.3% |
| 1518 B transfer over copy | 39%, 38% | 38.9%, 37.8% |
| XPM against FLASH and ONVM/AF_XDP | -10/-12, -16/-27/-20/-29% | -10.3/-12.5, -16.2/-26.7/-20.0/-28.6% |
| ONVM on mlx5 over XPM | 2.1, 1.9, 1.7x | 2.13, 1.89, 1.70x |
| Cycles per packet at 1518 B, 1.312 Mpps | 16.5, 11.4, 21.4, 21.5k | 16.5, 11.4, 21.4, 21.5k |
| Rate x p99 RTT at 192 B over 32,768 | +0.2 to +1.0% | +0.2 to +1.0% (10 trials) |
| out-of-buffer / missing packets | 1.01-1.17, 13 runs | 1.010-1.167, 13 runs |
| Recovery gap, reclamation | 92.6, 1.88 ms | 92.60, 1.88 ms |
| 20 Dec replay passes, XPM and adapter | 4,4,2,3 and 3,0,5,5 | the same |

Polling check: XPM uses 28.0-28.3 Gcycles/s at every common load and 28.5-29.7 at every PDR. Cycles per packet therefore count cores, as the paper says.

## Sources used for novelty and premise checks

- mlx5 commit c2273219baa5 (start at 128 outstanding, stop at 10, frames up to 252 bytes)
- bpf-examples issue 61 (size dip and the `xdp_tx_mpwqe off` workaround, 2022)
- DPDK 24.11 AF_XDP guide (busy polling, shared UMEM, no RX/TX in secondary processes)
- FLASH repository
- SIGMETRICS 2027 call for papers

```json
{
  "rubric_version": "1.0",
  "paper_commit": "0fb73c51",
  "reviewer": "systems and networking",
  "wrote_any_part_of_paper": false,
  "confidence": 4,
  "scores": {"C1": 2.5, "C2": 2.5, "C3": 3.5, "C4": 2.5, "C5": 3, "C6": 3, "C7": 3.5},
  "evidence": {
    "C1": "Need argued by one hypothetical operator (s1); motivating chain shows no gain (Table 6); benefit only for forwarding NFs (Table 4); native NFs must be ported to XPM's interface (s2, s7)",
    "C2": "New combination, but parts are in CNDP, the DPDK AF_XDP PMD and ONVM (s8); the adapter runs the same chain and s6.1 says recovery could be added to it; driver copy path and workaround known since 2022 [15]",
    "C3": "Precise ownership protocol and guard (s3.2-3.4), 20 hardware kills with balanced audits and 5,000 fixture attempts (s6.6); kills only at 64 B and 0.5-1.0 Mpps, fixture models the manager",
    "C4": "Claims recompute and gaps are disclosed, but Table 9 is unmatched in XDP program and its order reversed between campaigns (s6.4); dedicated adapter 12-15% below the equivalent 4-NF ONVM chain without comment (Tables 2, 9); no adapter on the motivating chain or in a failure test",
    "C5": "Registered intervention confirms the copy path (Table 7), Eq. 3 within 3.7% but post hoc with four informative points; Eq. 1 off by 1.6-7.5x (s6.3.3); IRQ model does not reliably beat a constant (Table 13)",
    "C6": "Careful prose and Table 1, but about 15 numbers in the abstract, five campaigns, two kernels, two programs, and differing rates for one chain on one day (Tables 2, 4, 17)",
    "C7": "Failed predictions and groups reported (Table 13, App. J, K); supplied CSVs reproduce 25-27 December tables; artifact only planned, no location (s5); one-NF latency and cycle comparison measured but not reported"
  },
  "caps": [],
  "desk_failures": ["D5: the PDF lists a planned artifact package but not where it will be hosted"]
}
```
