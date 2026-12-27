# Review: XPM, Zero-Copy Interoperability for Heterogeneous Network Function Chains

Reviewer role: systems and networking (NFV, DPDK, AF_XDP, NIC drivers). Rubric 1.0. Paper commit 55397886.
I wrote no part of the paper. Confidence: 4. I read all 27 pages and recomputed from `data/`. I read no earlier review.

## Summary

XPM is a manager process that owns the AF_XDP sockets of two ports, puts one pinned DPDK mbuf on every frame of a shared UMEM, and lets rebuilt OpenNetVM (ONVM) secondary processes and functions compiled into the manager pass frames to each other without copying. The paper measures a four-stage mixed chain against copying, against two adapters that run everything inside ONVM, and against several forwarders, and it finds a transmit copy path in the mlx5 driver that costs up to 62% of capacity for frames of 128 to 256 B. The honest result is narrow: XPM is no faster than a simpler adapter, uses 1.9 times its cycles, shows no throughput gain on its own motivating chain, and its distinguishing benefit is recovery after an ONVM NF exits.

## Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem | 2.5 | §6.2 and Table 6: the chain that "matches our motivating example" gains nothing from transfer, and the adapters were not run on it. §7: standalone AF_XDP applications cannot run in XPM. Recovery is exercised on this chain (§6.6), so the case is not empty. |
| C2 Novelty | 3.0 | §8: shared UMEM, per-frame headers and home pools exist in CNDP; the DPDK PMD shares a UMEM across ports. New: pinned mbufs for ONVM secondaries plus an owner-tag sweep (§3.4), and the measured mlx5 copy path (§6.3.1). §6.1 says the recovery protocol "could be added to an adapter". |
| C3 Design | 3.5 | §3.2 to §3.4: precise states, guard, grace period and fault model. Tests: 20 live trials and 5,000 fixture attempts (§6.6). Live kills run only at 64 B and at 0.5 or 1.0 Mpps, and half use SIGTERM. |
| C4 Evaluation | 2.5 | Table 9 is unmatched (classifier against redirect). The "within 4%" reference is not the fastest one-port AF_XDP system in the authors' own data. The adapters were never run with split interrupts (§6.3.2). The same O2A chain at 1518 B is 27 to 41% faster in one campaign than in later ones, without a stated cause. Most of this is disclosed. |
| C5 Modelling | 3.5 | §6.3.1, Table 7: a causal finding confirmed by a driver flag and a one-byte size change, with preregistered outcomes, also seen in xdpsock. Equation 3 is post hoc and informative at three of its twelve settings. The registered IRQ model fails (Table 13). |
| C6 Presentation | 3.0 | Clear prose and good Figure 5, but §6 reads as a dated campaign log. O2A at 1518 B with the classifier is 3.69 Mpps in one paragraph of §6.2 and 2.81 to 2.90 in Table 4, with no remark. |
| C7 Reproducibility | 3.5 | Trial-level CSVs regenerate Tables 2, 3, 4, 7, 9, 11, 13 and Equation 3. Failed predictions are reported. The artifact is only "planned" (§5), and Figures 7 and 8, §6.2 "both directions" and the 14–15 December campaign are not in the inputs. |

Weighted total 2.95. With cap K3: **2.5, weak reject**.

## Caps

**K3 applies.** Two headline claims need a condition that the abstract omits.

1. *"A model … calibrated on four settings, predicts the saturated rate of twelve others within 4.0%."* The authors wrote the model after they had all sixteen rates. §6.3.1 says it "has not been tested on new ones". At nine of the twelve settings a constant per program does as well or better. I reran `copy_path_model.py`. Only redirect 192 B, classifier 192 B and classifier 256 B test the copy branch. Classifier 256 B repeats the redirect 256 B calibration rate, because both programs hit the same bottleneck. The real content is one new frame size, 192 B, interpolated between two calibration sizes. Meanwhile the model that was registered in advance missed by up to 90% (Table 13), and the abstract does not say so.
2. *"within 4% of a one-port AF_XDP forwarder that runs no NFs."* The reader takes this as the ceiling of AF_XDP on this host. It is not. In `review3-reference-trials.csv`, by the paper's own saturation rule, one-port ONVM over AF_XDP running **four NFs** saturates at 4.58 Mpps (64 B) and 4.60 Mpps (1024 B). XPM at 4.13 and 4.14 is 10% below that. FLASH reaches 4.45 at 1024 B, 7% above XPM. The paper never mentions this. The reference was also saturated only at 64, 128, 1024 and 1518 B, not at 384 or 768 B, which the sentence covers.

Either one alone would be a wording request. Together they carry the abstract's answers to "what sharing costs" and "what limits it".

K1 no: 16 DOIs and 6 documentation links that I checked resolve and match. K2 no: I found no false headline claim that the paper hides. K4 no: the strongest missing baseline, a mixed chain over the mlx5 PMD, is named in §6.4. K5 no.

## Abstract, sentence by sentence

| Sentence | Verdict | Evidence |
|---|---|---|
| Operators "may hold NFs written for two frameworks" | Misleading in context | XPM runs one of the two. A native NF must be compiled into the manager against XPM's holder interface. Existing AF_XDP applications "fall outside that interface" (§7). |
| Descriptors and pools differ, so a mixed chain must copy or track ownership | Accurate | |
| XPM lets compatible ONVM NFs and in-process native NFs share buffers on a stock kernel | Accurate | "Compatible" covers four named NFs (§3.2). |
| XPM binds, transfers, reclaims | Accurate | §3.1 to §3.4 |
| 4.14 Mpps, within 4% of a forwarder without NFs | Misleading | Cap item 2. Each XPM rate is the median of two 5 s trials. The value also depends on both interrupts sharing one core: with split interrupts the *slower* classifier confirms 4.26 Mpps at 64 B (§6.3.2). |
| Between 128 and 256 B a backlog makes the driver copy | Accurate | Table 7, `egress-inline-trials.csv` |
| Copying persists and removes up to 62% | Accurate on this host | 1 − 1.560/4.141 = 62%. Persistence is inferred from per-trial totals. |
| Two-state model predicts twelve others within 4.0% | Misleading | Cap item 1. The arithmetic is right (3.98%). |
| Transfer carries 38–39% more 1518 B packets | Accurate, condition missing | 2.902/2.089 and 2.811/2.040. Measured with the classifier only, while the capacity headline uses redirect. |
| When encryption limits the chain, no capacity gain | Accurate but uninformative | The encryptor is unoptimised table-based AES (weakness 3). |
| Similar loss-limited rates, 1.9× cycles, because more cores poll | Accurate for cycles; "similar" is generous | 21,378/11,363 = 1.88. Rates range from −51% to +37% (Table 3). |
| Frameworks built for one kind are faster in our tests | Misleading | §6.4 reports a campaign in which XPM was 1.03 to 1.06× *faster* than ONVM over AF_XDP. Programs are unmatched. The native case is one NF, not a chain. |
| 20 trials that kill an NF under load; every buffer; 92.6 ms | Accurate, loosely worded | Median 92.603 ms, zero unaccounted frames. Ten of 20 use SIGTERM, which the upstream ONVM library catches for an orderly stop. Load is 0.5 or 1.0 Mpps at 64 B. The audit runs at shutdown. |

## Numbers I recomputed

| Quantity | Paper | Mine |
|---|---|---|
| Saturated redirect rate, 64/384/768/1024/1518 B | 4.11–4.15 | 4.131, 4.146, 4.111, 4.141, 4.131 (n = 2 each) |
| Model constants and worst held-out error | 23 ns, 154 ns, 4.0% | 23 ns, 154 ns, 3.98% |
| XPM below saturated xdpsock | 2–4% | 2.4, 2.3, 3.6% at 64, 1024, 1518 B |
| Cycles, XPM against fused, 1518 B | 1.9× | 1.88×; 28.05 against 14.91 Gcycles/s |
| Lead over fused adapter when saturated | 6–8% | 7.6, 7.4, 5.6% |
| Transfer against copying, 1518 B | 39%, 38% | 38.9%, 37.8% |
| Receive gap, reclamation | 92.6, 1.88 ms | 92.603, 1.885 ms |
| Replay passes, XPM / adapter | 4,4,2,3 / 3,0,5,5 | same |
| Out-of-buffer ratio, 13 of 56 runs | 1.01–1.17 | 1.010–1.167 |
| XPM below one-port ONVM over AF_XDP with 4 NFs, saturated | not reported | 9.7% (64 B), 10.0% (1024 B) |
| Copying against transfer, saturated, 256 B | not reported | copying 1.638, transfer 1.561: copying is 5% *faster* |

The tables are transcribed correctly. My objections concern what was compared, not arithmetic.

## Strengths

1. **The driver finding is real and useful.** A socket that reports zero copy can still copy in the driver, 256 and 257 B differ by almost a factor of two, and toggling one flag removes the effect. The outcomes were registered first. Tests at 64 and 1518 B would miss it.
2. **Unusual candour.** Table 3 shows a −51% session. Table 13 shows failed predictions. §6.4 reports the reversed campaign. §7 states the scope.
3. **Careful ownership protocol.** The boundary guard, the grace period, and the burst record that closes the gap between dequeue and tagging show real engagement with crash windows.
4. **Good loss localisation.** Matching `rx_out_of_buffer` to missing sequence numbers, with user-space drop counters at zero, is convincing.
5. **The saturated rate is reported beside the loss-limited rate**, which is good advice for systems with a slow state.

## Weaknesses, most important first

**1. The main comparisons run in a configuration that hides the cost being measured (§6.1, §6.3.2, Tables 2 and 8).**
Both queue interrupts share CPU 23, which is also on a different NUMA node from the NIC-side cores (§5). The paper shows that this core is the limit: giving the transmit interrupt its own core lifts the classifier from 2.81–3.01 to 4.26 Mpps at 64 B. Every design that hits this ceiling looks alike. So "sharing buffers costs little" and "the designs have similar rates" mostly say that the kernel stage is the same.
It is also unfair to the adapter. The fused adapter uses about 15 of XPM's 28 Gcycles/s, so roughly four of the nine budgeted cores sit idle. One of them could take the second interrupt. XPM has no spare core. "All other mixed-chain results use the shared layout, for the adapters too" discloses the fact but not the consequence. The adapter at an equal core budget is the comparison that decides whether XPM is worth using, and it is missing.

**2. The closest reference is not a ceiling, and the authors' data show it (abstract, §6.4, Tables 9 and 10).**
See cap item 2. The loss-limited rates printed in the paper already hint at it: ONVM over AF_XDP with four NFs confirms 4.04 and 4.29 Mpps in Table 9, above the 3.76 Mpps of the "forwarder without NFs" in Table 10. The text does not comment. If placement explains the gap, the paper must match placement or say so.

**3. The motivating scenario does not support the system (§1, §6.2, Table 6).**
- The chain carries 16 kpps at 1518 B, about 24 MB/s. The upstream README for this encryptor says the implementation is not optimised and uses no hardware support. A core with AES-NI is roughly two orders of magnitude faster. The paper calls it "the upstream encryptor" and never says this. "Encryption limits the chain" is therefore a property of tutorial code. The interesting regime, where a copy and the NF cost similar time, is untested, as §6.2 admits.
- The adapters were not run on this chain.
- XPM hosts no existing AF_XDP function. Porting a monitor to the holder interface is not clearly less work than porting it to mbufs, which is all the adapter needs. The paper gives no porting effort.

**4. The same configuration gives different answers in different places (§6.2, §6.4, Figure 8, Tables 2, 4 and 9).**
For the O2A chain with two ONVM and two native forwarders and the classifier:

| Frame | Reported loss-limited rates (Mpps) |
|---|---|
| 1518 B | 3.69 (16 Dec); 2.90 and 2.87 (19 Dec); 2.81 and 2.62 (25 Dec) |
| 64 B | about 3.9 with remote workers (12–13 Dec, Figure 8); 2.32, 2.81, 2.93 (19 Dec); 2.94, 3.01 (25 Dec) |

The 3.69 Mpps is a rate within the loss limit, yet it is 22% above the 3.01 Mpps that the same program and size deliver when *saturated* on 25 December. §6.2 prints 3.69 without comment, a page after Table 4. XPM's one-NF ONVM chain fell from 4.21 to 3.23 Mpps while the ONVM baseline moved by only 3 to 5% (implied by the 1.04–1.06 ratio). Something changed that hurts XPM and not its baseline. Until it is found, the ranking in Table 9, the "price" sentence in the abstract, and the statement that the classifier costs 4.14 to 3.06 Mpps may all describe one kernel build.

**5. The model is weaker than advertised, and persistence is asserted (§4, §6.3.1).**
Beyond cap item 1: two rates give two constants, and *c*₁ = 154 ns per line is read as "the order of a main-memory access". The interrupt core is on a remote NUMA node, and nothing tests that reading, for example with a node-local core or a cache-miss count on that core. The dedicated adapter saturates at 2.48 Mpps at 128 B, below the model's 3.0. The paper does not say whether it was copying, so the reader cannot tell whether the constants belong to the driver or to XPM. "Metastable" needs a hysteresis test: lower the load and show that the slow state survives, or show a within-trial time series. The data hold only per-trial totals. One xdpsock trial at 192 B copied 47% of frames, which suggests switching within a trial. For xdpsock the effect is strong in only two of six trials. A third (192 B, 6% copied, 2.3% loss) contradicts the text, which counts one of three at 192 B.

**6. The one benefit that adapters lack is not compared (§6.1, §6.6).**
Recovery is the reason to choose XPM. The paper reads the ONVM source and "did not kill an adapter NF". This is an easy experiment. It would show frames leaked per kill and time to starvation. In the other direction, a native crash takes down the manager and both chains, which is worse than in the adapter. Packets lost during the 92.6 ms gap, about 90,000 at 1 Mpps, are not reported.

**7. Baseline gaps.**
- FLASH is a chaining system but is compared with one NF. Its zero-copy chaining needs a custom kernel, a point that would help XPM and is not made.
- The DPDK 24.11 PMD reaches 1.03 Mpps, a quarter of the authors' patched 20.05 driver. The DPDK guide asks for `napi_defer_hard_irqs` and `gro_flush_timeout` with busy polling. The paper does not say whether they were set. A number with an unknown cause should not sit in Table 10.
- Redirect-only XPM was not run on single-kind chains (stated in §6.4). It is the obvious way to match Table 9.
- Copying and transfer were not compared by saturated rate, which §7 recommends. The data show no difference at 64 and 128 B and a 5% advantage for copying at 256 B.

**8. Generality.** One host, one NIC family, one queue. This AMD generation does not place NIC data directly in the cache, so the per-line cost of the driver copy could be much smaller on Intel.

**9. Related work.** Token-passing ownership of shared buffers between runtimes appears in recent serverless data planes such as Palladium (arXiv 2505.11339, 2025). It should be cited and contrasted.

## Checks from rubric section 8

1. Data against text: the ONVM-over-AF_XDP saturated rates (weakness 2) and the 256 B copying advantage (weakness 7).
2. Configuration against itself: fails at 1518 B and 64 B (weakness 4).
3. Controls: the shared 64 B control of 2.32 Mpps is low; the paper says so and uses the other sessions.
4. Search effort: unequal at 1518 B, disclosed with a corrected 4.9% lead.
5. Missing conditions: listed in the abstract table.
6. Premise: the paper correctly says that the mlx5 PMD also keeps the kernel driver.
7. Cycles × rate: constant at 28.0–28.3 Gcycles/s, so the metric counts polling cores. The paper says so.

## Desk checks

| Check | Result |
|---|---|
| D1 pages | Pass. Technical content ends on page 20. Appendices follow the references. The CFP limits them to supporting correctness; Appendices C to E add results and should be trimmed or justified. |
| D2 anonymity | Pass. No names in the text or PDF metadata. |
| D3 AI use | Pass (§5). |
| D4 references | Pass for the 22 links I checked. |
| D5 artifact declaration | Fail in the PDF: "planned artifact package", with no host and no list of what will be public. |
| D6, D7 | Cannot be checked from the PDF. |

## Questions for the authors

1. What do the fused adapter and redirect-only XPM reach with split interrupts at the same nine-core budget?
2. Why does one-port ONVM over AF_XDP with four NFs saturate about 8% above xdpsock with none? Which core served the xdpsock interrupt?
3. Why did XPM lose 20 to 25% between the two campaigns while the ONVM baseline did not? Have you booted the old kernel again?
4. After a trial enters the copying state at 256 B, does it recover when you lower the load to 2.0 Mpps? To 1.5?
5. What is *c*₁ with the interrupt on a NIC-local core?
6. How many frames does an adapter lose per SIGKILL, and how many kills stop it?
7. In the SIGTERM trials, does the NF run its normal shutdown path?
8. Were the NAPI deferral settings applied for the DPDK 24.11 PMD?

## Fixes most likely to raise the score

1. **Correct the abstract** (removes K3). Say the model was fitted after the measurements and is informative only for 128 to 256 B. Give the 10% gap to ONVM over AF_XDP, or match placement and remeasure. Say that 4.14 Mpps assumes one shared interrupt core. Say that one campaign reversed the single-kind ranking.
2. **Test the model on new settings**: 160 and 224 B, both programs, frozen constants, registered first. This is a day of work and could move C5 to 4.
3. **Run XPM and both adapters with split interrupts at an equal core budget** (C4).
4. **Kill an adapter NF** and report leaked frames, survival and lost packets (C1, C2, C4).
5. **Replace the encryptor** with an AES-NI version, or sweep NF cost between forwarding and 1 µs, and include the adapters (C1).
6. **Resolve the kernel regression**, and run redirect-only XPM in Table 9 (C4, C6).
