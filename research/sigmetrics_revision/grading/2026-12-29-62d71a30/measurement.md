# Review: XPM, zero-copy interoperability for heterogeneous NF chains

Reviewer role: measurement and modelling. Rubric 1.0. Paper commit 62d71a30. I wrote no part of the paper. Confidence 4 of 5.
I read the PDF text in full, checked pages 1, 5, 13, 15, 16, 26 and 31 as images, and recomputed from `data/`.

## 1. Summary

XPM is a user-space manager that lets unmodified-source OpenNetVM secondary processes and in-process AF_XDP functions share one UMEM, pass frames by ownership transfer, and recover the frames of a killed ONVM process. The evaluation, on one host and one NIC family, studies when avoiding the crossing copy raises capacity, a copy path in the mlx5 driver that persists under backlog, the cost against adapters that run everything inside ONVM, and recovery after a kill. The measurements are unusually well audited and the failures are disclosed, but the models are elementary, half of the registered expectations failed, the paper's main comparison (XPM against the adapters) is not explained by the model, and several abstract numbers are the favourable end of what the data show.

## 2. Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem | 3.0 | The need is argued ("may want", abstract and §1), with no operator evidence. The motivating chain (scanner, encryptor, flow monitor) gains nothing in rate at 1518 B and 9% over the adapters at 64 B (§6.2). It does gain recovery (§6.6). |
| C2 Novelty | 3.0 | Shared UMEM, fixed per-frame headers and home-pool return exist in CNDP (§1, §8). New: permanent pinned mbufs for ONVM secondaries, one ownership and recovery protocol over both runtimes. The driver copy path and its workaround were known ([1], [15], [23]). Its persistence for one buffer pool is new. |
| C3 Design | 3.5 | Precise ownership states and invariants (§3.2, Fig. 3), RCU-style retirement and owner tags (§3.4). 20 kills recovered with a balanced audit, 5,000 fixture runs. Load is only 0.5 to 1.0 Mpps at 64 B, about a quarter of capacity. A native NF crash stops both chains. Conservation is audited only at shutdown. |
| C4 Evaluation | 2.5 | Five-trial confirmations, interleaving, and 5 to 6 sessions for the main comparison support the direction of most claims. But the FLASH claim about "chains" rests on one NF (Table 6), the 8–9% is the highest session at each repeated size it covers (Table 3), the 600 ns limit comes from an overload where copying has collapsed (Fig. 5), and four cells of Table 2 have search brackets of 21 to 25%, not "up to 12%" (§5). |
| C5 Modelling | 3.0 | A clean causal finding: a one-byte change and a driver flag remove the loss (Table 5), and the drained backlog equals the pool in 11 of 12 trials. Eq. 2 works past the knee. Eq. 3 fails its held-out sizes by 23 to 36%, and its successor fails at 3 of 5 scored sizes. 12 of 24 registered expectations failed (Table 13). The adapters fall up to 36% below Eq. 2, which the paper does not say. |
| C6 Presentation | 3.0 | Sentences are clear and the abstract has three findings. The evaluation reads as a log of three kernel builds and about ten dates. §4 still presents Eq. 3 as the model after §6.3.1 refutes it. The 1.7× in the abstract appears nowhere in §6.4. |
| C7 Reproducibility | 3.5 | The supplied scripts run and reproduce the numbers I tried. Every registered failure is in Table 13. The PDF only promises an artifact, gives no location, and part of the older results exist only as summary values. |

Weighted total before caps: 2.95 (2.9 to 3.0 after rounding). With K3: **2.5, weak reject**.

## 3. Caps

**K3 (2.5) holds.** Abstract: "On chains of one kind it leads FLASH and OpenNetVM over AF_XDP by 6–25% on our latest kernel." The FLASH comparison is a single forwarder, not a chain (Table 6, "1 native NF"; §5 "single-forwarder"; the data hold no FLASH run with more than one NF). FLASH exists to link NFs, and that function was never exercised. Both FLASH figures (12.5% and 25%) set the upper part of the range; the real chains in Table 6 (four ONVM NFs) give 6–15%. The missing condition matters: Appendix M says that a one-NF native chain runs inside the RX thread and that XPM loses about 10% (4.67 to 4.21 Mpps at 64 B), mostly from one to two NFs. That is close to the whole 64-byte lead. The abstract omits the condition, and neither §6.4 nor §7 says that a FLASH chain was not measured.

This is one sentence and it is easy to fix. A supporting reason, not sufficient alone, is that the 8–9% lead over the adapters is labelled "latest session" but not that it is the best session and that earlier ones disagree.

K1, K2, K4 and K5 do not hold. K4: §6.4 states that no mixed chain over the mlx5 PMD was built, and that it could win.

## 4. Desk checks

| Check | Result |
|---|---|
| D1 | Pass. The conclusion ends on page 20. References and appendices follow. |
| D2 | Pass for the PDF. Risk for the artifact: the crash logs in `data/` contain an unexplained local name (`amma_l2fwd`, `AMMA_NF_FINAL`) that could identify the testbed. |
| D3 | Pass (§5, use of generative AI). |
| D4 | Spot check only. RFC 9971, FLASH (DOI 10.1145/3772052.3772258), the NFV-SDN 2023 driver study and the 2022 mlx5 report exist and support their sentences. I did not check all 41. |
| D5 | Fail. "The planned artifact package includes ..." gives no location and no statement of what will be public. |
| D6, D7 | Cannot be checked from the PDF. |

## 5. Numbers I recomputed

| Claim | My value | Agrees? |
|---|---|---|
| XPM 4.042 against 3.724 Mpps at 64, 512, 1024, 1518 B (Table 2) | +8.5 to +8.6% | Yes |
| Transfer against copying at 1518, 1024, 512 B | 2.00×, +65.0%, +17.3% | Yes |
| Saturated rate, copying off to on: 128 B and 256 B | 4.00 to 3.01 (−25%), about 3.98 to 1.56 (−61%) | Yes |
| Eq. 3 on 13 post-hoc cells | worst 3.7%, mean 1.2%; constant per program: mean 21.6% | Yes |
| Eq. 3 and packing rule on new sizes | +23 to +36%; +24.2, +26.5, +26.0% at 176, 232, 240 B | Yes |
| Eq. 2 on added work | transfer at most 3.5%; copying 7.7% at 600 ns | Yes |
| IRQ model, mean absolute error | 10.8% and 29.2%; constant 9.0% and 28.1% | Yes |
| Recovery gap | 52.3 ms (5 trials), 94.8 ms (15 trials), 0 frames unaccounted | Yes |
| XPM against fused adapter, cycles per packet | 1.86 to 1.88× at 4 sizes. Against the dedicated adapter 1.3× | Yes ("up to twice") |
| Bypass against XPM | 2.13× and 1.89× in the same session. 1.70× only with a rate from another session | Partly |
| Search resolution "1% to 5%, or up to 12%" (§5) | 25.0% (copying, 64 B); 21.2% (transfer and both adapters, 256 B) | **No** |

## 6. Abstract, sentence by sentence

| Claim | Verdict | Evidence |
|---|---|---|
| Operators may want to mix; the runtimes differ; a chain must copy or track owners | Accurate as hedged | No evidence of demand (§1) |
| XPM lets compatible NFs, rebuilt from unmodified source, share buffers on a stock kernel; transfers ownership | Accurate | §3, §3.6 |
| mlx5 copies 128 to 256 B frames, costing 25–61% of saturated rate | Accurate | Recomputed. The path covers all frames up to 256 B, and the cost appears from 128 B |
| At 192 and 256 B the state lasts until a buffer pool has drained | Accurate, incomplete | Only if the load falls below the slow rate. At 1.05 to 1.10 times it, no trial recovers (§6.3.1) |
| Avoiding a copy pays up to about 600 ns of NF work at 1518 B | **Misleading in value** | 578 ns uses copying at 1.636 Mpps under a 4.3 Mpps overload. At the loss limit copying gives 2.021 Mpps and the same equation gives 462 ns (weakness 3) |
| Transfer doubles, adds two thirds, adds nothing | Accurate for 1518 B, redirect program, build 163 | 17% at 512 B, tie at 128 B. With the classifier on build 149, 30–53% (App. F). The frame size is only in the sentence before |
| 8–9% more than adapters, 64 and 512–1518 B, latest session; up to twice the cycles | Accurate as worded, selective | Highest session at 64, 1024 and 1518 B. Medians over sessions are +7.5, +2.2 and +7.5%. One session trails at three sizes |
| On chains of one kind leads FLASH and ONVM by 6–25% | **Misleading** (K3) | FLASH was measured with one NF only. One session |
| With an inspecting program these orders change with the kernel | Accurate | §6.4, Table 18 |
| ONVM on the DPDK driver is 1.7–2.1× as fast | **Misleading by placement** | Measured on build 149 against the slow classifier, but placed after redirect results on build 163. §6.4 says 2.1× and 1.9×. The 1.7× is not derived anywhere in the paper. Against the redirect rates of Table 6 the ratios would be about 1.7× and 1.2× (across builds). This understates XPM |
| XPM recovers every buffer in 20 of 20; medians 52 and 95 ms | Accurate | Recomputed |
| Adapters resumed in none of 27 | Accurate, but weak evidence | In 18 of 27 the manager refused the replacement, because the harness reused the ID or the core. Only 9 trials test an admitted replacement. ONVM has no recovery for a killed process, so this confirms a missing feature |

No sentence is false.

## 7. Strengths

1. Interventions, not only correlations. The one-byte change (256 to 257 B), the driver flag, the disabled-copy control after the same overload, and the light start that also enters the slow state form a good causal argument (§6.3.1).
2. Registration of expectations before the trials, with every failure listed beside the bound (Table 13). This is rare and valuable.
3. Repeated sessions for the main comparison, with the bad session and the mixed replay shown (Tables 3, 19, Appendix P).
4. Separation of saturated and loss-limited rates, and an explicit ranking rule (§5).
5. Honest reporting of where simpler designs win: half the cycles for the fused adapter, faster kernel bypass, no gain for full payload work.

## 8. Weaknesses, most important first

**1. The FLASH claim is about chains, and no FLASH chain was measured** (abstract, §1, §6.4, Table 6). See K3. The single-NF case also exercises none of XPM's contribution: no crossing, no second runtime, no ring.

**2. The model does not explain the paper's main comparison, and the paper does not say so** (§4, §6.1, Fig. 5 left). Eq. 2 with the 33 ns demand is drawn for the two XPM modes only. I applied it to the adapters in the same figure. From 200 ns on both deliver 13 to 36% less than it predicts. Their excess time is nearly constant: `1/X − W` is 185 to 196 ns from 200 to 800 ns of work, against 21 to 22 ns for transfer from 300 ns on. So in overload the adapter's last NF costs about 165 ns per packet more. That is the strongest regularity in the data on why XPM wins, and the text only says that overload exaggerates the difference. The registration file suspects cache effects of a standing queue of about 16,000 packets. The paper mentions neither the constant nor the hypothesis. A SIGMETRICS paper has to explain this.

**3. The 578 ns crossover depends on the chosen overload** (abstract, §6.2, Fig. 5). Eq. 1 assumes constant demands, but copying delivers 1.96 Mpps at 2.13 offered, 1.91 at 2.5 and 1.64 at 4.3. Its demand per packet therefore rises from about 485 to 611 ns with load. The crossover is `1/X_copy − 33`: 578 ns at 4.3 Mpps offered, 480 ns near saturation, 462 ns at the confirmed rate. At the loss limit the model is in fact excellent (within 1% for transfer and copying at 200, 400 and 600 ns, by my calculation, which the paper does not report), and it then says that the gain ends near 460 ns. The abstract combines a doubling measured at the loss limit with a crossover measured in overload. The rule "less than roughly 600 ns" (§6.2) is too generous for a loss-limited operator. No loss-limited point lies between 400 and 600 ns.
Also, transfer is not overloaded at 0, 100 and 200 ns. It loses 0.2 to 1.3% at 4.3 Mpps offered, so the agreement there mostly restates the offered rate, and 4.254 Mpps does not meet the paper's own definition of a saturated rate (loss above 5%).

**4. "8–9%" has less precision and generality than it suggests** (abstract, Tables 2, 3).
 - The identical 3.724 and 4.042 at four sizes come from two search grids (98% of 3.8 and of 4.125 Mpps). They are not four independent estimates of 8.5%.
 - The session has the highest lead at 64, 1024 and 1518 B. At 1024 B the other five sessions give +5.6, −4.2, +1.9, +2.5 and +1.4%.
 - It is also the only session on this kernel and with this search rule, so kernel, grid and system are confounded.
 - By the saturated rate, which §5 prefers for judging capacity, the lead over the better adapter in the same data is 6 to 7%.
 - No interval over sessions is given for any headline.
 I would write "a few percent (median +2 to +8% over 5 to 6 sessions)", as the conclusion already does.

**5. Search resolution is misreported, and it decides some cells** (§5, Table 2). §5 says up to 12%. In the 28 December data copying at 64 B passed 3.906 and next failed at 4.883 Mpps (25%). At 256 B transfer and both adapters have 21% brackets and copying 6%. Consequences: "at 64 B [transfer] leads by 5.6%" is not supported, since copying saturates slightly higher (4.31 against 4.24 Mpps) and its limit was not located. The order of all four systems at 256 B is a search artefact. A registered outcome ("within 10% at 64") was scored on such a cell.

**6. Most quantitative predictions failed, and §4 does not say so.** Of 24 registered expectations, 12 failed. Those that held are mostly one-sided bounds ("at least 25% more", measured 113%). Those from an equation with a tight bound mostly failed: Eq. 3 at new sizes, drain time by 1.5 to 3.5 times, the slow rate, one time per descriptor, the 224-to-232 B step, copying at 600 ns, the 800 ns lead. Eq. 3 was written after its data, then refuted. The replacement was refuted too, and the two-times rule was found after the trials. §4 presents Eq. 3 without this. Its 13 "checks" contain 4 that test the copy term, which is a small sample at sizes that happen to be multiples of 64. The IRQ model (Appendix B) loses to a constant as registered.

**7. A narrative skips a contrary point** (§6.2, Fig. 5 right). The text says that the lead over copying falls from 112.6% at 64 bytes to 85.5% at 512. It omits that it rises to 130.7% at 256, and does not say that it goes from 10.2% at 1024 back to 25.3% at 1472. Copying delivers 1.52, 1.18, 1.20, 1.46 and 1.24 Mpps with depth. That is not "a longer scan also slows the copy". Two of these cells are bimodal (1.46, 1.46, 1.28 and 1.24, 1.24, 1.49), so three trials and a median are not enough. The plot shows the points, the text does not.

**8. The copying baseline is not described or shown to be good** (§6.2). 578 ns for 1518 bytes is about 2.6 GB/s, which looks low for this processor class. The paper does not say which thread copies, which routine, whether it prefetches, or why it slows under load. The size of every transfer gain depends on it.

**9. The same configuration varies by more than the effects.** Redirect XPM at 64 B: 1.76 to 4.04 Mpps. Classifier transfer at 128 B on 19 December: 2.95 in one campaign and 2.42 in another, unexplained (Appendix P). Classifier at 1518 B on 25 December: 2.81 and 2.62. The classifier moved 35% between kernel builds with the same binary, cause unknown. One 5 s trial with 1.67% loss set a rate 55% low. RFC 9971 addresses this search problem and the paper did not use it.

**10. Failure tests are not matched** (§6.1, §6.6). XPM: build 149, half SIGTERM, supervised restart. Adapters: build 163, SIGKILL only, external restart. No adapter with a minimal liveness check was built, although §6.1 says that the protocol could be added.

## 9. Checks from rubric section 8

1. Contradicting data: weaknesses 2, 3, 5 and 7.
2. Same configuration compared with itself: weakness 9.
3. Controls: the shared-interrupt control at 64 B (2.320 Mpps) is 17 to 23% below other sessions. The paper says so and uses the conservative gain (41%).
4. Same search on both sides: same rules within a session, but different grids and brackets (weakness 5).
5. Missing conditions: FLASH chain length, best session, overload crossover, classifier in the bypass ratio.
6. Premise against vendor documents: §2 correctly says that the mlx5 PMD coexists with the Linux driver, which weakens the case for AF_XDP. The paper accepts this.
7. Cores divided out: rate times cycles is constant (28.0 to 28.3 against 14.9 to 15.2 billion per second), so the metric counts polling cores. The paper says so.

## 10. Questions for the authors

1. How does XPM compare with FLASH for two and four native NFs?
2. What are the extra 165 ns per packet in the adapters once an NF saturates? Do they vanish with a shorter ring?
3. What is the crossover at the loss limit, with points at 450, 500 and 550 ns?
4. Which code and thread perform the crossing copy, and what does a tuned copy reach?
5. Where does 1.7× come from, and what is the bypass ratio on build 163 with the redirect program?
6. Why does copying deliver more at 1024 scanned bytes than at 256?
7. How many boots does each kernel build represent?

## 11. Fixes most likely to raise the score

1. Say "a single FLASH forwarder" in the abstract and §1, or measure FLASH chains of 2 to 4 NFs. This removes K3.
2. Report the lead over the adapters as a median and range over sessions, with the saturated lead beside it.
3. Fit and report the adapter's per-packet demand, then test its cause with a ring-size intervention. This could raise C5 to 3.5 or 4.
4. Restate the crossover at the loss limit (about 460 ns) and in overload (578 ns), and add points between 400 and 600 ns.
5. Put the final two-time packing model in §4, test it on new sizes with a baseline, and state 12 of 24 in the body.
6. Correct the resolution statement in §5, and rerun or drop the 64-byte copying cell and the 256-byte row of Table 2.
7. Give the 256-byte scan point in the text and more trials for the bimodal cells.
8. Repeat the single-kind and bypass comparisons in a second session on build 163.
