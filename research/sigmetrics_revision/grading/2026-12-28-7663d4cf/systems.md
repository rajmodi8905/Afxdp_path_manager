# Review: XPM, Zero-Copy Interoperability for Heterogeneous Network Function Chains

- Reviewer role: systems and networking (NFV, DPDK, AF_XDP, eBPF/XDP, NIC drivers)
- Rubric 1.0. Paper commit 7663d4cf. I wrote no part of this paper and read no earlier review.
- Materials: the 28-page PDF, its text, the rendered figures, and `data/`. I used web search for prior work and references.
- Confidence: 4

## 1. Summary

XPM is a user-space manager that registers one UMEM with two AF_XDP sockets and gives every frame a permanent pinned DPDK mbuf, so rebuilt OpenNetVM (ONVM) processes and callbacks inside the manager can pass frames without copying payload, and it reclaims the frames of a killed ONVM NF. The evaluation shows that forwarding chains are limited by the kernel path on a shared interrupt core, that the mlx5 driver's inline-copy path cuts capacity at 128 to 256 B, and that ownership transfer helps only when NFs do almost no work. The paper is unusually honest, but its own results show a simpler adapter matching XPM with half the CPU, no throughput gain on the motivating chain, and several unexplained 15 to 25% shifts that are as large as the effects it reports.

## 2. Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem and significance | 2.5 | §6.2 and Table 6: on the chain that "matches our motivating example", transfer gives no capacity gain. The adapters were not run on it. The need for the combination is argued in §1 and §2, not shown. |
| C2 Novelty | 2.5 | §1 and §8: shared UMEM, per-frame headers and home-pool return are in CNDP, and pinned external-buffer mbufs are a DPDK facility. New: crossing to ONVM secondary processes and the cross-runtime frame audit (§3.4). The driver effect and its workaround were already public [15, 23]. |
| C3 Design and correctness | 3.5 | §3.2 to §3.4, Figure 3, Table 11: clear states and invariants, 20 live kills with zero unaccounted frames, 5,000 fixture trials against a model of the manager. Nothing exhaustive, and kills only at moderate load and 64 B. |
| C4 Evaluation soundness | 2.5 | Tables 2, 4, 9, 17 and §6.4: claims are supported as worded and most gaps are disclosed. But programs are unmatched in Table 9, the ONVM order reversed between campaigns, the strongest baseline was not built, and all mixed results use a poor interrupt layout. |
| C5 Modelling and insight | 3.0 | §6.3.1, Table 7, Figure 5: a causal effect confirmed by intervention (flag off, 256 against 257 B). Equation 3 works in a limited range. The interrupt model loses to a constant on both registered sets (Table 13). |
| C6 Presentation | 3.0 | An expert can follow it. Two XDP programs, two kernels, three layouts and up to three rates per configuration make it hard for anyone else. |
| C7 Reproducibility and integrity | 3.5 | Hashed trial-level data, failed predictions and failed groups are reported. The artifact is still "planned" (§5), and several results have no trial-level data in `data/`. |

Weighted total: 2.8 (weak reject). No cap applied.

## 3. Caps considered

- **K1, K2: no.** I found no fabricated result, no invented reference among those I checked, and no false abstract claim.
- **K3: considered, not applied.** The closest case is the abstract's adapter sentence (section 4, S9). It does not say that XPM runs its faster redirect-only program there. With the classifier, XPM confirms 17 to 29% less than the fused adapter at 64, 1024 and 1518 B on both 19 and 25 December. I do not apply the cap for three reasons. The sentence stays true with either program, because XPM leads at 128 B. The adapters also run a redirect program, so the printed comparison is the matched one. Tables 2 and 17 print the classifier rates.
- **K4: no.** The obvious strongest baseline, a mixed chain over the mlx5 PMD, is missing, but §6.4 says so and says it could win.
- **K5: no.** No criterion is at or below 2.0.

## 4. Abstract, sentence by sentence

| # | Claim | Verdict | Evidence |
|---|---|---|---|
| S1-S3 | Operators may combine ONVM and AF_XDP | Accurate as "may" | No operator, trace or survey supports the need. |
| S4 | A chain that keeps both must copy or track ownership | Accurate, slightly narrow | An adapter over the AF_XDP PMD avoids the problem by using one pool. §1 says this, the abstract only later. |
| S5 | Compatible ONVM NFs, rebuilt from unmodified source, share buffers with in-process native NFs on a stock kernel | Accurate | §3.2, §3.6. "Native NF" means a callback inside the manager, not an AF_XDP application. The abstract does say "in-process". |
| S6 | Transfers ownership instead of payload and reclaims buffers of a failed ONVM NF | Accurate | Table 11 and `revision-recovery.csv`: unaccounted and overcounted are 0 in all 20 trials. |
| S7 | One host, one queue per port, one core for both ports' interrupts; most loss is at the NIC receive queue; about 4.1 Mpps at most sizes | Accurate, conditions stated | I recompute 13 of 13 lossy runs with a counter ratio of 1.01 to 1.17, and 4.11 to 4.15 Mpps at 64, 384, 768, 1024 and 1518 B. The limit belongs to this interrupt layout (weakness 3). |
| S8 | At 128 to 256 B the driver copies, and XPM loses 27 to 62% in overload; 64 and 1518 B do not show it; disabling it avoids it | Accurate for redirect-only XPM, incomplete for XPM | Recomputed for redirect-only: 27, 48 and 62% at 128, 192 and 256 B. For the classifier, the program behind most experiments in Table 1: none at 128 B (3.11 against 3.06 Mpps), 32% and 49%. The previous sentence names redirect-only; this one and the first bullet of §1 do not repeat it. |
| S9a | With forwarding NFs and the slower program, transfer carries 38 to 39% more 1518-byte packets; none when encryption limits | Accurate, with false precision | 2.902/2.089 = 1.39. The 38% divides by 2.040 Mpps, a copying rate that failed one of five trials. The confirmed ratio of Table 4 is 1.53, and the paper's own lower bound is 30%. 1518 B is the best size: other gains run from -6% to +18%. |
| S9 | The adapter uses about half the cycles because fewer cores poll; neither leads at every size and session | Accurate as worded, missing condition | 11,363 against 21,378 cycles per packet at 1.312 Mpps. The throughput half is for redirect-only XPM and does not say so, although the sentences before and after it name the slower program. |
| S10 | With one kind of NF, trails FLASH by 10 to 12% and ONVM over AF_XDP by about a quarter in the latest tests | Accurate | Recomputed: -10.3 and -12.5% for FLASH in one session. ONVM is -16 to -29% confirmed and -26 to -28% overloaded. The abstract omits that earlier campaigns gave the opposite order, which works against XPM. |
| S11 | ONVM over the NIC's DPDK driver is 1.7 to 2.1x as fast with one NF | Accurate | 6.891/3.234 = 2.13, 5.512/3.234 = 1.70. |
| S12 | 20 kills at moderate load, every buffer accounted for, median gap 92.6 ms | Accurate | Recomputed 92.6 ms. It pools two groups: 52 ms (five ONVM-only) and 95 ms (15 mixed). |

I call no abstract sentence false, and none misleading enough for a cap. S8 and S9 need the program name.

## 5. Numbers recomputed from `data/`

| Quantity | Paper | Recomputed |
|---|---|---|
| Table 2, all 16 PDR cells and pass counts | as printed | match |
| Saturated rates and count | 4.11 to 4.15 Mpps, 77 trials, 27 to 62% loss | match |
| Cycles per packet at 1518 B | 16.5, 11.4, 21.4, 21.5 thousand | 16,454, 11,363, 21,378, 21,547 |
| Cycles per second | 28.0 to 28.3 and 14.9 to 15.2 billion | match |
| Table 9 and overloaded ONVM gap | -10 to -29%, 26 to 28% | match |
| Rate times p99 at 192 B | 0.2 to 1.0% above 32,768 in ten trials | match |
| Recovery gap | 92.6 ms (50.8 to 103.5) | match |
| Table 13 mean errors | 10.8 and 29.2% against 9.0 and 28.1% | match |
| "When both are overloaded, transfer delivers 55% more" | 55% | matches only when two different campaigns are mixed (weakness 6) |

## 6. Strengths

1. **Real integration work.** One pinned mbuf per frame lets unmodified ONVM NF source work on AF_XDP frames. The boundary guard and home-pool rule are precise.
2. **Recovery is tested on hardware.** SIGKILL trials include the scan, encrypt and monitor chain. The stock-manager premise is right: in the public ONVM source, `onvm_nf_stop` runs on a stop message and drains only the rings.
3. **The 256 against 257 B test is a clean intervention.** It was registered in advance, and the 257-byte control answers the objection that the flag also disables multi-packet descriptors. The pool-size product at 192 B is a neat diagnostic.
4. **The paper reports against itself.** Failed registered predictions, a reversed ranking, a simpler design that wins on CPU, and faster kernel bypass are all in the text.
5. **It explains that cycles per packet count polling cores** (§6.1, §7), a mistake many papers make.

## 7. Weaknesses, most important first

**W1. The evidence argues for the adapter, not for XPM (§1, §6.1, Tables 2 and 3).**
The fused adapter matches the loss-limited rate with 1.9x fewer cycles, and a crash of a native function stops one ONVM process instead of the whole manager. The paper keeps two advantages for XPM. The first is that native functions "keep their own interface". But §1 says an AF_XDP program must be ported to "a callback over a frame's address and length". An adapter can offer the same callback in a few lines, because an mbuf holds both values. The second is recovery, and §6.1 says "the same protocol could be added to an adapter". The paper read the stock manager's source but never killed an adapter NF, so the one remaining benefit has no measured baseline. I cannot name a deployment for which this paper shows that XPM is the right choice.

**W2. The motivating chain shows no benefit, and the interesting regime is not measured (§6.2, Table 6).**
The scan, encrypt and monitor chain delivers 16.15 kpps at 1518 B, about 0.2 Gb/s on a 100 GbE port, because the encryptor uses software AES and needs over 40 µs per packet. The other workload does no work at all. The paper computes a break-even of about 500 ns per packet, then says it did not measure NFs between the two extremes. Real NFs, including AES with hardware instructions, sit much closer to that point. The adapters were not run on this chain either.

**W3. The headline limit belongs to a poor interrupt layout (§6.3.2, Table 8, §5).**
All mixed-chain headline results put both queue interrupts on CPU 23, on a different NUMA node from the NIC. Moving one interrupt to a second core raises the confirmed classifier rate from 2.320 to 4.260 Mpps at 64 B, and by 41 to 52% over four other sessions. That confirmed classifier rate is above the 4.13 Mpps at which the faster redirect-only program saturates in the shared layout. So "about 4.1 Mpps" and "the kernel path sets the rate" describe this placement. The VPP AF_XDP documentation that the paper cites asks for a dedicated receive core on the NIC's node. The layout is disclosed, but the main comparisons should also be run in a good one. The effect is larger than every design difference in §6.1.

**W4. The comparison with single-kind platforms is unmatched, and its sign is unstable (§6.4, Table 9).**
XPM runs a program that parses each packet, and both baselines run a redirect program. The authors own a redirect-only build, which is 35% faster in the mixed chain, and did not run it here. On the earlier kernel XPM led ONVM over AF_XDP by 3 to 6% and FLASH by about 15%. On the later one it trails by a quarter and by 10 to 12%. XPM's one-NF rate fell from 4.21 to 3.234 Mpps, while FLASH moved from 4.05 to 4.18. A shift that hits only the system with the packet-reading program points at that program on that kernel. Booting the older kernel, or running redirect-only XPM, would test this in a day. A performance paper cannot leave its largest regression unexplained.

**W5. Rates for one configuration disagree by as much as the claimed effects.**
- Classifier O2A chain, 64 B, all on 19 December: 2.320 (§6.3.2), 2.805 (Table 4), 2.930 (Table 17).
- Same chain, 128 B, same day: 2.417 (Table 17), 2.943 (§6.3.2), 2.953 (Table 4). Appendix J says the difference is not explained.
- With copying disabled, 4 of 9 fixed trials at 3.0 Mpps (128 to 256 B) fail the 0.1% limit, yet the same settings are "confirmed" at 3.67, 3.67 and 3.31 Mpps. Loss is not monotonic in load, so the PDR as defined in §4 is not a stable quantity here. The paper gives the count (7 of 18 over all sizes) but not this consequence.
- §5 says the limit "moves by up to 55% between sessions (Table 3)". Appendix J says the 1.76 Mpps behind that figure came from one failed 5 s trial that stopped the search. The data confirm that no rate above 1.81 Mpps was tried. This is a failed search, not a moving limit, and the -51.3% entry should not be used in the session count of §6.1.

**W6. One comparison breaks the paper's own rule (§6.2).**
§6 promises to compare across sessions "only where the text says so". "When both are overloaded, transfer delivers 55% more" does not say so. In the copying campaign, transfer at 1518 B was never offered more than 3.0 Mpps and never lost more than 0.16%. The 55% divides the classifier's saturated rate from the adapter campaign (3.013) by the copying rate of the copying campaign (1.942). The number may well be right, but the text must say this.

**W7. The strongest baseline was not built (§6.4).**
The mlx5 PMD leaves the Linux driver bound and can take selected flows, as §2 says. That removes "keep the NIC shared with the host" as a reason for AF_XDP. ONVM on that PMD is 1.7 to 2.1x as fast with one NF, and §6.4 says a mixed chain on it "could outperform every mixed chain we measured". The remaining reason, hosts that depend on XDP programs, needs the classifier or something richer. With the classifier, XPM trails the fused adapter by 17 to 29% at three of four sizes in both sessions (Table 17). §6.1 concludes that the designs have "similar loss-limited rates" and does not mention this.

**W8. The copy-path finding is known, and its cause stays open (§6.3.1).**
The public issue [15] already gives the slow sizes, the driver feature responsible, and the workaround. New here are the persistence under load and the cost in a chain. The fitted 160 ns per line is five to seven times what the paper's own copy and the transmit-only test need, so the copy itself is not the cost, and the paper offers two untested explanations. Only four cells test the copying term, all after the fact. On the earlier kernel one 128-byte trial beat the model limit by 20%. Bistability is suggested, but no trial lowers the load to look for hysteresis.

**W9. Latency is used as evidence but not explained (Table 5, §6.1).**
In `compact-review-points.csv`, redirect-only XPM at 1518 B has a p99 RTT of 150 µs at 1.31 Mpps and 94 µs at 4.00 Mpps. A tail that falls by a third at three times the load suggests batching or interrupt moderation. Until that is explained, p99 at a light common load is weak evidence for transfer.

**W10. Scope.** One host, one NIC family, one queue, one crossing per packet, stateless NFs, trusted code, and a native crash that stops both chains. Two unexplained host freezes are reported in §7. All of this is disclosed.

## 8. Questions for the authors

1. What can a native function do in XPM that it cannot do behind an `(address, length)` callback in a fused adapter?
2. What does redirect-only XPM deliver on the chains of Table 9, and what does the classifier deliver on the older kernel today?
3. If an NF is killed inside a multi-producer `rte_ring` enqueue to the next NF, after it moves the producer head and before it moves the tail, do the other producers stall? The fault model names only the "shared allocator".
4. Did any of the 20 kills hit an NF while it held a private burst? How many frames did the tag sweep recover, against the ring drain?
5. Does the 1.6 to 2.1 Mpps state at 192 and 256 B end when the load drops below that rate? Does it change with the send-queue size?
6. Why does p99 RTT fall as load rises?
7. Does the split interrupt layout change the order of XPM and the adapters?

## 9. Fixes most likely to raise the score

1. **C4 and C1:** run XPM and both adapters on the motivating chain and on NFs of 100 ns to 2 µs per packet, including hardware AES.
2. **C4:** run redirect-only XPM in Table 9, and explain the drop between kernel builds.
3. **C4:** repeat the adapter comparison with split, NIC-local interrupts.
4. **C1 and C2:** kill an adapter NF and measure what is lost. Alternatively, build the mixed chain over the mlx5 PMD and show what XPM keeps that it does not.
5. **C5:** vary the send-queue size and step the load down inside a trial, to settle the cause of *c* and test for hysteresis.
6. **C6, text only:** name the XDP program in every abstract sentence with a rate. State that the 55% crosses two campaigns. Correct the "55% between sessions" statement in §5. Say in §6.1 that classifier XPM trails the fused adapter at three sizes.

## 10. Desk checks

| Check | Result |
|---|---|
| D1 length | Pass. The body ends on page 20, references are on 21 and 22, appendices follow. The call lets appendices only support claims in the body and does not oblige reviewers to read them. |
| D2 anonymity | Pass on what I saw: no names or identifying links in the PDF text or `data/`. |
| D3 AI disclosure | Pass, §5. |
| D4 references | Pass on the sample I checked: [1], [7], [10], [15], [18], [23], [31]. I did not check every entry. Consider citing X-IO (NetSoft 2023) and the longer MiddleNet report (arXiv 2303.04404). |
| D5 release declaration | Not complete in the PDF. §5 lists the contents of a "planned" package but no hosting location. The call asks for this at submission. |
| D6, D7 | Cannot be checked from the materials. |

## 11. Recommendation

Weak reject (2.8). The engineering is careful and the reporting is honest. The paper does not yet show a case where a reader should choose XPM over the simpler adapter, and its performance story rests on one poor interrupt layout and an unexplained regression. I would argue for Resubmit over Reject, because the missing experiments are specific and feasible.

## Sources consulted

- https://github.com/xdp-project/bpf-examples/issues/61
- https://github.com/torvalds/linux/commit/c2273219baa5
- https://raw.githubusercontent.com/sdnfv/openNetVM/master/onvm/onvm_mgr/onvm_nf.c
- https://doc.dpdk.org/guides-20.11/nics/af_xdp.html
- https://s3-docs.fd.io/vpp/26.10/developer/devicedrivers/af_xdp.html
- https://www.rfc-editor.org/info/rfc9971
- https://api.crossref.org/works/10.1145%2F3772052.3772258
- https://shixiongqi.github.io/_pages/papers/xio-netsoft23.pdf
- https://arxiv.org/pdf/2303.04404
- https://www.sigmetrics.org/sigmetrics2027/pages/cfp.html

## JSON

The JSON block is in `systems.json` beside this file.
