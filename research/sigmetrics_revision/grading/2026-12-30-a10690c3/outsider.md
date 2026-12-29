# Review: XPM: Zero-Copy Interoperability for Heterogeneous Network Function Chains

- Rubric version 1.0. Paper commit a10690c3.
- Reviewer role: non-specialist SIGMETRICS reader. My area is performance evaluation of storage and distributed systems. I know AF_XDP, DPDK and OpenNetVM by name only.
- Involvement: I wrote no part of this paper and read no earlier review or score.
- Basis: **I had only the PDF.** I read all 36 pages, including the appendices. I did not open any data, code or repository. "Recomputed" below means from numbers printed in the paper.
- Confidence: 3.

## 1. Summary

The paper builds a manager (XPM) that lets network functions (NFs) written for two packet runtimes, OpenNetVM and AF_XDP, work on the same packet buffers by passing buffer ownership, and that recovers the buffers when an OpenNetVM NF dies.
It then measures one four-stage chain on one host and finds three limits. The NIC driver copies 128 to 256-byte frames when it is backed up, avoiding a copy helps only while no NF is slower than the copy, and the second runtime costs up to 1.9x the CPU cycles for throughput close to that of a simpler design.
The study is unusually honest, but its main ranking depends on the XDP program, kernel build and core layout, its best validation claim is much weaker than it sounds, and the motivating chain gains almost nothing.

## 2. Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem and significance | 2.5 | The need is argued ("may want", §1) and not shown. The intro's own example (scanner, encryptor, flow monitor) shows no benefit at 1518 B, where XPM and both adapters carry 20.9 kpps, and +9% over the adapters at 64 B (0.648 against 0.592 Mpps, §6.2). Transfer and copying tie there (Table 15). A scanner and router chain does benefit, 3.026 against 1.814 and 2.69 Mpps, so this is not a 2. Native functions must be ported for XPM as well (§1, §2). |
| C2 Novelty | 3.0 | Permanent mbufs over a shared UMEM plus cross-runtime reclamation is a combination that no compared system offers (§1, §8). The parts are known (CNDP, ONVM). The driver copy path and its workaround were also known [1, 15, 23]. What is new is the persistence and the packing law (§6.3.1). |
| C3 Design and correctness | 3.5 | Clear state machine, invariants and guard (§3.2, Fig. 3). 30 hardware kill trials of XPM with balanced audits (§6.1, §6.6) and 5,000 fixture attempts. All kills are at 0.5 to 1.0 Mpps, a quarter of capacity or less. A crash of a native NF stops everything (§7). The stall of the copying mode is unexplained (App. H). |
| C4 Evaluation soundness | 3.0 | Matched binaries, interleaving, six adapter sessions and a layout search for each system (Tables 2, 3, 20). But there is one host and one NIC, orders flip with the kernel build (§6.4), the saturated rates behind the 7–9% are mostly not shown, and PDR gaps are the size of a search step. The paper discloses most of this. |
| C5 Modelling and insight | 3.5 | The driver effect is causal and confirmed by two interventions (Table 5), and it also appears in xdpsock and the fused adapter. The rate × delay = pool diagnostic is useful elsewhere. Against this, the IRQ model fails its held-out test (28–29% error, no better than a constant, App. B), recovery time is off by 1.5–3.5x, and the "six new sizes" test has little power (weakness 1). |
| C6 Presentation | 2.5 | The sentences are clear, but the paper has no single message. A non-expert loses the thread on pp. 11–12, 14 and 17–19. Some numbers conflict (weakness 6). Table 13 runs off page 33. |
| C7 Reproducibility and integrity | 3.0 | Failed predictions and excluded trials are reported openly (Table 13, App. E). The artifact is only "planned" (§5), with no location. The results of four registered outcomes cannot be found (App. H, Table 13). |

Weighted total by the rubric's formula: 3.0, borderline.

## 3. Caps

None applied.

- **K3, considered and not applied.** The abstract says that a model "predicts its rate within 1.0% at six new sizes". This is literally true, and §6.3.1 reports the seventh size and the two failed versions. It overstates how much was tested (weakness 1). Finding 1 itself, that the driver copies and what this costs, does not depend on this sentence. If a panel member holds that the sentence is a headline claim on its own, K3 is arguable.
- **K3 for recovery, considered and not applied.** "Never resumes" holds for SIGKILL only. After SIGTERM the stock adapter resumes in 5 of 5 trials. SIGKILL is the closer analogue of a crash, so the claim is fair in spirit but needs the word.
- **K4 not applied.** The strongest missing baseline, a mixed chain over the NIC's own DPDK driver, is absent, but §6.4 says so and says that it could win.
- **K5 not applied.** No criterion is at or below 2.0.

## 4. Desk checks

| Check | Result |
|---|---|
| D1 | **To verify.** The body ends on page 20, but 14 pages of appendices follow the references. The rubric exempts references and says nothing of appendices. Table 13 also overflows the bottom of page 33. |
| D2 | Pass from the PDF. I saw no names or identifying links. |
| D3 | Pass (§5). |
| D4 | Not checked. I had no web access. |
| D5 | **Fail as written.** §5 lists the contents of a "planned" package but not where it will be released. |
| D6, D7 | Cannot be judged from the PDF. |

## 5. The outsider test

**After the abstract and introduction only.**
- Problem: yes, I can state it. Two packet runtimes describe and own buffers differently, so chaining them needs a copy or an ownership protocol.
- Idea: yes. Give every buffer a permanent descriptor in both worlds and pass ownership.
- Main result: no. I had four findings, each with its own exceptions, and the sentence "XPM is therefore not the fastest way to forward packets". I could not tell whether the paper is about a system or about the mlx5 driver.

**The abstract, sentence by sentence.**

| # | Sentence (shortened) | Clear? | Supported by the body? |
|---|---|---|---|
| 1 | Operators may want to chain two kinds of NFs | Yes | Argued by example only |
| 2–3 | What OpenNetVM and AF_XDP are | Mostly. "XDP" is never explained | Yes, §2 |
| 4 | A mixed chain must copy or track owners | Yes | Partly. The adapter baseline does neither. It moves the native code |
| 5–6 | XPM shares buffers and transfers ownership | Yes. "Compatible" is explained only on p. 5 | Yes, §3 |
| 7 | We ask what limits such a chain with one queue per port | Yes | Yes |
| 8–9 | A zero-copy driver can still copy, and mlx5 copies small frames when backed up | "mlx5" is never tied to a NIC | Yes, §6.3.1 |
| 10 | This costs 25–61% at 128 to 256 B | "Redirects" and "saturated rate" are undefined here | Yes. 4.00 to 3.01 Mpps is 25% |
| 11 | The state outlasts the overload until a pool has drained | Yes | Yes when load falls below the slow rate. Above it, the state never ends in 8 s |
| 12 | A model fixed in advance predicts within 1.0% at six new sizes | Reads as strong validation | **Overstated.** See weakness 1 |
| 13 | Avoiding a copy pays up to about 460 ns of NF work at 1518 B | Yes | Yes at the loss limit. Under overload transfer still leads by 10% at 600 ns |
| 14 | Transfer doubles the rate, adds two thirds, adds nothing | Omits the size, 1518 B, and the program | Yes on build 163 with redirect. With the classifier on build 149 the gain is 39–53% |
| 15 | The second runtime costs CPU time more than speed | Yes | Yes |
| 16 | Overloaded XPM delivers 7–9% more in best layouts | Omits that 128 and 256 B were not tested | **Not checkable.** Rates are printed for one size only (Table 17) |
| 17 | Within 0.1% loss, from 5% less to 8% more | Yes | Yes, Table 2. The gaps are within one search step |
| 18 | Up to twice their cycles and every core | Yes | Yes, 21.4 against 11.4 (Table 21) |
| 19 | Leads OpenNetVM by 6–15% and FLASH by 7–25% | FLASH is not introduced. It is unclear whether "best layout" still applies | Yes, Table 6. A 6% lead is one step |
| 20 | Orders change with the kernel, and the direct driver was about 2x faster | Hard to parse | Yes, §6.4 |
| 21 | XPM recovers every buffer, median 89 ms | Yes | **89 ms appears nowhere in the body.** It gives 85, 52, 95 and 92.6 ms |
| 22 | The stock adapter never resumes, and needs 2.2 s with a watchdog | "Killed" is ambiguous | For SIGKILL only |

**Terms that I could not resolve.** mlx5 (used on p. 1; the NIC model appears on p. 9 with no link between them), XDP (never expanded), Mpps, NAPI and softirq (p. 3), XSK and XSKMAP, EAL and memzone (p. 3), SR-IOV (p. 2), "learning frames" (p. 10), "NEXT action" (p. 23), "confirm" used as a measured quantity, and PDR, which the introduction calls the "loss limit".

**Where I got lost.**
- p. 9: X, X*, X(W), X_p(S), R_p and later "the slow rate X" and X_0 are all rates. Equation 3 is given before the reader knows why a driver has descriptors.
- pp. 11–12: §6.1 gives three answers to one question, +8% in the remote layout, −5 to +8% in the best layouts, and −3 to −5% in "our first XPM layout". I had to reread it three times.
- p. 14: the "best layouts" paragraph changes layout, load and metric at once.
- p. 17: "raises the saturated rate by 35%, though on build 163 by only 2%" is offered as support, and it reads like a refutation.
- pp. 18–19: the xdpsock paragraph calls it the closest reference, then not a ceiling, then compares four chains in three layouts.

**Figures and tables.** Figures 1 and 3, Table 5 and the left half of Figure 5 work well for me. Figure 2 repeats Figure 1 with more detail than I could use. Figure 7 (left) places redirect and classifier markers at offset sizes without saying so. Table 1 is necessary, which is itself a warning, because it takes 20 rows of program, build and date to know which numbers may be compared. Table 13 is cut off.

**One message?** No. The strongest finding concerns the driver and applies to any AF_XDP forwarder. The title and the contributions concern interoperability.

**What I would take away.** (1) If delivered rate times delay equals the buffer pool, the system is sitting in a self-sustained slow state. (2) A loss-limited rate measures that state and not capacity. (3) Cycles per packet of a polling system mostly count its cores. These are good lessons, and §7 gives them one paragraph.

## 6. Strengths

1. A real causal result. One extra byte, or one driver flag, removes a loss of 29–48% (Table 5).
2. The load-drop experiment (Fig. 6) shows the backlog equal to one pool in 11 of 12 trials, which confirms the latency argument by a second route.
3. Rare candour. Table 13 lists 12 failed predictions. The paper reports sessions where it loses, a stronger design that it did not build, and that a fused adapter needs half the cycles.
4. Layouts were searched for the baselines too, by a rule registered in advance.
5. The added-work experiment turns "avoid copies" into a threshold that a designer can use.

## 7. Weaknesses, most important first

**W1. The main model validation has little power (abstract, §6.3.1, Fig. 7 right, App. L).**
Appendix L says that a frame of S bytes takes ⌈S/16⌉ segments, and the model's rate depends on S only through that count. I computed the count for each "new" size:

| New size (B) | Segments | Calibrated size with the same count (B) |
|---|---|---|
| 120 | 8 | 128 |
| 168 | 11 | 176 |
| 200 | 13 | 208 |
| 216 | 14 | 224 |
| 236 | 15 | 232, 240 |
| 248 | 16 | 256 |
| 136 | 9 | none measured (no usable trial at 144 or 136) |

For all six reported sizes the model must return a rate already used to set its two constants. The one registered size with a new input, 136 B, gave no usable trial. Linear interpolation between the neighbouring measured sizes, using the model's own values, would also be within about 3% at five of the six. Only 248 B separates the two (about 13%). So the test confirms the 16-byte rounding and that the rates repeat. It does not show that the model extrapolates. The previous version did meet new segment counts. It held at 208 B and missed by 24–27% at 176, 232 and 240 B (Table 13), and the second constant was then added to fit those sizes. The abstract mentions neither this, nor the seventh size, nor the two failed versions. The constant also drifts: 1.88–1.96 µs on build 149 against 1.80–1.90 on build 163, and the same day's 256 B slow rate is 1.65 in one place and 1.52–1.54 in another (p. 16).

**W2. The motivating case shows almost no benefit, and the need is not shown (§1, §6.2, App. G).**
The introduction asks for a scanner and encryptor feeding a flow monitor. For that chain the paper itself says that at 1518 B "neither the handoff nor the design matters". No existing AF_XDP application is run, and §2 says that such code must be ported to XPM's interface anyway. An operator who must port can port to the adapter, which needs half the cycles. The other reason, sharing the NIC with Linux, is undercut by §6.5, where XPM, loaded above its limit, leaves TCP 0.18 to 42 Mbps out of 16.5 Gbps. No lower load was tested. The headline rates also use the redirect-only program, which passes nothing from its queue to Linux.

**W3. The headline throughput ranking is fragile, and part of it cannot be checked (§6.1, Table 2, Table 17).**
- The 7–9% lead when overloaded "at all four sizes" has printed rates for 1518 B only (4.91 against 4.60, which is 6.7%).
- The −5 to +8% PDR result is about the size of the search's 5–10% steps. One trial of five at 0.11% loss moves a result by 10%.
- "Best" layouts were chosen by saturated rate. For PDR they are not best. At 64 B the adapters fall from 3.724 to 3.398 and 3.205, and at 512 B XPM falls from 4.041 to 3.980. The +37% at 64 B is therefore +25% against the adapters' own better layout.
- With 200 ns of added work the adapters lose an unexplained 165–175 ns per packet more than XPM (App. S) and deliver 28–31% less in overload than they confirm. The 75% lead in §6.2 rests on this. It may be a defect of the patched baseline.
- §5 calls the saturated rate a way "to judge capacity". Appendices H and S show that it falls with offered load for copying and for loaded adapters.

**W4. The copying baseline looks weak, and it breaks (§6.2, App. H, Table 17).**
2.021 Mpps at 1518 B is about 3 GB/s for one core, by plain `memcpy` "without prefetching". That looks slow to me for a server core, even allowing for the crossing work, and both "doubles" and the 460 ns rule are set by it. In the best layout copying delivers under 0.01 Mpps in four of five cells, for reasons called "open". A design that collapses for unknown reasons is not a settled reference. The doubling itself comes from one session, one program and one kernel. The other sessions give 39–53%.

**W5. Results depend on kernel build, program and layout, on one host and one NIC (§6.4, §7, Table 1).**
XPM's classifier rate moves from 3.8 to 3.1 to 4.1 Mpps over three builds of one kernel version, with no cause found, and the rankings against ONVM and FLASH flip with it. The copy threshold, the 460 ns rule and the layout results are all from one platform. The cost, latency, direction, TCP and bypass results come from the older builds, so the paper never shows one complete picture of one configuration. Most of §6.2 and §6.3 also uses the remote interrupt core that §6.1 finds slower. The introduction's "2–4% below an AF_XDP forwarder without NFs" suggests a ceiling that XPM itself passes by about 15% once interrupts move (4.91 against 4.23–4.29).

**W6. Numbers that conflict or cannot be traced.**

| Quantity | Values |
|---|---|
| Recovery gap | 89 ms (abstract only), 85 (§6.1), 52 and 95 (§6.6), 92.6 (Table 9). "24 times faster" fits 89, not 85 (26x) |
| 1518 B scan and encrypt chain | 16.15 kpps (Table 15) against 20.9 kpps (§6.2), with no comment |
| Fused adapter on that chain | App. E says its confirmed rate is not used. §6.2 quotes 20.9 kpps for "both adapters" |
| O2A 1518 B classifier on build 149 | "only 2.62–2.90" (§6.2), but Table 20 also has 2.36 |
| Classifier 128 B on 19 December | 2.417 (Table 20) against 2.953 (Table 14), disclosed as unexplained |
| 4.6 Mpps saturated for the four-NF ONVM chain | Attributed to Table 19, which prints only PDRs |
| Redirect 128 B PDR | 2.19 to 3.24 over sessions (Table 3) |

**W7. Registered outcomes are missing (App. E, App. H, Table 13).**
Appendix E says that Table 13 lists every outcome. Appendix H cites four registered for the best layouts. The table shows no such group, and it runs off page 33. For a paper that leans on registration, this must be fixed.

**W8. The failure comparison is one-sided (§6.1, §6.6).**
Only ONVM processes are killed. A native crash stops all of XPM but one process of an adapter. The paper says so in the body and not in the abstract. The contributions list says "best-effort recovery", while the abstract says "recovers every buffer". Most of the adapter's 2.2 s comes from one-second polls. XPM's own ONVM library shortened such a sleep to 1 ms (§6.6), so the comparison is partly between two constants.

**W9. Little uncertainty is reported.** The main tables give medians of three or five trials with no spread. For gaps of 3–9% the reader needs intervals.

## 8. Questions for the authors

1. Which measured trial tests the packing model at a segment count that was not used to set the two times?
2. What are the saturated rates of all three systems at 64, 512 and 1024 B in the best layouts?
3. Where does 89 ms come from, and does it pool SIGTERM with SIGKILL?
4. How do the 2x and 460 ns results change with a prefetching or non-temporal copy, or with the copy on its own core?
5. Why does a loaded NF in the adapters cost 185–196 ns per packet beyond the added work, against 21–22 ns in XPM?
6. What were the four registered outcomes of the best-layout runs, and did they hold?
7. Would an adapter with the one-second polls shortened recover as quickly as XPM?
8. Is there an operator or code base that has this mixed chain today?

## 9. Fixes most likely to raise the score

1. **C5 and C4.** Test the packing model at a new segment count, or restate the claim: "six sizes that share their packing with measured ones; the one new packing gave no usable trial".
2. **C4.** Print the best-layout saturated rates with spreads, choose layouts for the metric that is reported, and repeat in a second session.
3. **C4.** Use a tuned copy as the baseline, and explain or fix its stall and the adapter's extra per-packet cost.
4. **C1.** Replace the motivating example with one where XPM helps, or run a real AF_XDP function next to a real ONVM NF, with the program that shares the port with Linux.
5. **C6.** Choose one message. I would lead with "a zero-copy path can hide a self-sustained slow state", with XPM as the vehicle. Report one kernel, one layout and one program in the body, and move the rest to the appendix.
6. **C6 and C7.** Fix the 89 ms, 20.9 kpps and Table 19 references, define mlx5 and XDP on first use, and make Table 13 fit with all rows.
7. **C7.** State where the artifact will be released.
