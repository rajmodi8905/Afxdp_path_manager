# Review: XPM: Zero-Copy Interoperability for Heterogeneous Network Function Chains

Reviewer role: non-specialist SIGMETRICS reader (performance evaluation of storage and distributed systems). I know AF_XDP, DPDK and OpenNetVM by name only.
Paper: commit ed3032be, 37 pages. Rubric version 1.0.
Involvement: I wrote no part of this paper. I read no earlier review.
Basis: **I had only the PDF.** I did not open any data, code or artifact, so every check below uses numbers printed in the paper. I could not do check 1 of rubric section 8 (search the data) or check 6 (vendor documentation).
Confidence: 2 of 5.

## 1. Summary

The paper presents XPM, a manager that lets OpenNetVM (ONVM) network functions and functions written to an in-process AF_XDP interface pass the same packet buffers along one chain, by transferring ownership instead of copying, and that recovers buffers when an ONVM function is killed. It then asks what limits such a chain: a NIC driver that silently copies small frames and stays in that slow state, a bottleneck rule for when avoiding a copy pays, and the cost of keeping two runtimes. Against the simpler design (run everything inside ONVM) the result is near parity in speed, at up to twice the CPU cycles, and the order depends on frame size, core layout, XDP program and kernel build.

## 2. Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem and significance (15%) | 3.0 | Plausible, but need is argued ("may want", p.1). The motivating chain is tested (§6.2, Real NFs): +12 to 19% over the adapters when the scanner reads 64 B, about 1% in overload when it reads everything. §1 says an existing AF_XDP program must be ported either way, and no such program is ported. |
| C2 Novelty (20%) | 3.0 | §8 credits CNDP with a shared UMEM across ports, fixed per-frame headers and home pools. New: permanent mbufs for ONVM secondaries, the cross-runtime audit and recovery, and the persistence of the driver's slow state (§6.3.1). The drop and its workaround were known [15, 23]. |
| C3 Design and correctness (10%) | 3.5 | Precise states, invariants and contract (§3.2 to 3.4, Fig. 3). All 40 kill trials of XPM resume, and the audits reported balance (§6.1, §6.6), but the load is at most 1.0 Mpps, at 64 B or an unstated size. No result is reported from the validation builds of §3.4. |
| C4 Evaluation soundness (25%) | 3.0 | Interleaved sessions, registered outcomes and open reporting (Tables 2, 3, 6, 13, 20). Against that: adapters denied a second interrupt core (§6.1), copying baseline not tuned and collapsing (App. H), leads the size of one search step, one NIC and host. |
| C5 Modelling and insight (15%) | 3.5 | Driver copying shown by intervention and seen in two other systems (Table 5, §6.3.1, Fig. 7). Eq. 2 predicts a held-out 1024 B test within 1.8% (App. M). Eq. 3 is untested at new packing counts, and the interrupt model does no better than a constant (App. B). |
| C6 Presentation (10%) | 3.0 | Problem, idea and limits are clear after the introduction (p.1 to 2). I lost the thread in §6.1 (p.10 to 12), §6.3.1 (p.15 to 17) and Table 13 (p.27 to 29). |
| C7 Reproducibility and integrity (5%) | 3.0 | Excellent disclosure of failed expectations and contrary sessions (Table 13, App. E, Q, S), but the artifact is "planned" (§5) and I could not check it. |

Weighted total: 3.1. Verdict band: borderline.

## 3. Caps

None applied.

- **K1, K2:** no evidence. I found no abstract claim that the body shows to be false, and contrary results are in the paper.
- **K3, considered and not applied.** The abstract compares "the best core layout that we found for each system". §6.1 says the adapters were not given a second interrupt core "although they have idle cores", and the same change raises XPM with its classifier by at least 41% at 64 B (§6.3.2). This is the closest case. I did not apply the cap because nobody knows the result, the abstract says "that we found" and that XPM uses every core, and the body states the omission plainly. If such a run showed the adapters clearly ahead, the sentence "a second runtime costs CPU time more than speed" would fall.
- **K4:** the strongest missing baseline, a mixed chain over the card's own DPDK driver, is missing, but §6.4 says so and says that it could beat everything measured.
- **K5:** no criterion is at 2.0 or lower.

## 4. Abstract, sentence by sentence

| # | Sentence (short) | Clear to me? | Supported by the body? |
|---|---|---|---|
| 1 | Operators may want to chain two kinds of NFs | Yes | Argued, not shown. One citation (MiddleNet) |
| 2, 3 | What OpenNetVM and AF_XDP are | Yes, a good short explanation | Background |
| 4 | A mixed chain must copy or track ownership | Yes | Yes, for a chain that keeps both runtimes. The adapter avoids both, which the reader learns only later |
| 5, 6 | XPM shares buffers, transfers ownership | Mostly. "Compatible" and "in-process interface" hide that existing AF_XDP programs must be ported | Yes, §3 and §7 |
| 7 | What limits such a chain | Yes | Yes |
| 8, 9 | A zero-copy driver can still copy | Yes, and the best sentence in the abstract | Yes, Table 5 |
| 10 | Up to 61% at 128 to 256 B, slow state lasts until a pool drains | "Saturated rate" is undefined here | Yes, Fig. 7. Incomplete: the pool drains only if load falls below the slow rate. At 1.05 to 1.10 times that rate no trial recovers, and no overload is needed to enter the state (p.16) |
| 11 | Avoiding a copy pays only while the copy is slowest | Yes | Yes, Fig. 5 and Table 2 |
| 12 | Doubles, adds two thirds, adds nothing | "Copying crossing" is jargon | Yes: 4.042/2.021 = 2.00, 3.026/1.814 = 1.67, 1.488/1.516 = 0.98. **Missing condition:** redirect-only program on build 163. With the classifier on build 149 the forwarding gain is 39 to 53% (§6.2). The two scanner results at the loss limit come from one session (§7) |
| 13 | A second runtime costs CPU time more than speed | "Second runtime" is not explained | Supported as measured. Depends on adapters that leave two to four cores idle |
| 14 | How the comparison is set up | Long, but clear | Yes, with the layout caveat in section 3 above |
| 15 | 5% less, same, 5 to 8% more, 10% behind with inspection | I had to read it three times | The numbers match Table 2. **Missing condition:** in the last clause only XPM runs the inspecting program. The adapters keep their redirect program (§6.1), so it is not a matched comparison. The 64 B result is left out |
| 16 | Up to twice the cycles and every core | Yes | Yes (1.9 times). See weakness 4 on what the metric means |
| 17 | 6 to 15% over ONVM, 7 to 25% over FLASH | Yes | Yes, Table 6. One boot, one FLASH forwarder and no FLASH chain |
| 18 | Orders can change, and DPDK driver is twice as fast | Yes, and honest | Yes. The factor is against XPM's classifier on its slowest build. Against the redirect rates of Table 6 I get 1.2 to 1.7, which crosses builds and is only indicative |
| 19 | XPM recovers every buffer and resumes | Yes | In every trial reported. Broader than the evidence: loads of at most 1.0 Mpps, and §3.4 calls recovery best effort and names a path that can lose a frame |
| 20 | An adapter resumes only with a watchdog | Yes | True for SIGKILL. **Missing condition:** after SIGTERM the stock adapter resumed in 5 of 5 trials (§6.1) |

I call no sentence false or materially misleading. Sentences 12, 15, 19 and 20 each need a condition.

## 5. Reading as an outsider

**After the abstract and introduction I could state** the problem (two packet runtimes with different buffer formats), the idea (one buffer with a permanent descriptor for each side, plus an owner tag) and the limits ("XPM is therefore not the fastest way to forward packets", p.2). That is better than most systems papers I review. I could not state one main result. I came away with four: the driver finding, the copy rule, parity at twice the CPU, and crash recovery.

**One message?** Not quite. It is a systems paper with a modest result and a measurement paper with a good one. The measurement findings (§6.3.1, §7) are what I would remember, but the title, Figures 1 to 3 and the first evaluation section sell the system.

**Where I got lost**

- p.1 to 2: "saturated", "sustains", "within the loss limit" and "confirms" are two metrics under four names. They are defined on p.8 and 9.
- p.3: NAPI, softirq, XSKMAP, EAL, memzone, KNI and TAP appear with no or one-word explanations. XSK (p.7) is never expanded.
- p.4 to 7: crossing, handoff, transfer and import seem to be one event. In §3.4 I lost which cases the owner tag, the burst record and the drop buffer each cover. A table of "where the frame is when the NF dies, and who finds it" would fix this.
- p.10 to 12: the central comparison. Three paragraphs hold dozens of numbers over two layouts, two programs, three builds and four sizes. Table 2 packs pairs such as 3.40/2.88 into cells and shows "two of three sessions".
- p.15 to 17: three model versions are told in the order in which they failed. I needed Appendix L to understand the packing rule.
- p.24 (Appendix B): after two corrections I no longer knew whether the model worked. The answer, that it is no better than a constant, should come first.
- p.27 to 29 (Table 13): very welcome as disclosure, but unreadable without the body.

**Figures.** Figures 1 and 2 are clear. Figure 5 is the best figure. Figure 6 draws one 0.90 X trial that takes about 660 ms, near the 0.95 X group, while the text gives only the median of 245 ms. There is no figure or table for the CPU comparison, the recovery comparison, or adapter latency.

**Do equal configurations agree?** Mostly, and differences are usually disclosed.

| Configuration | Rates in the paper | Explained? |
|---|---|---|
| O2A, 1518 B, classifier | 3.69 (build 138), 2.36 to 2.90 (build 149) | No, "not explained" (p.14) |
| O2A, 128 B, classifier, 19 December | 2.953 (Table 14), 2.417 (Table 20) | No (App. Q) |
| O2A, 1518 B, classifier, 25 December | 2.811 and 2.624 | Yes, search step (App. S) |
| O2A, 64 B, adapters, build 163 | 3.724 in the shared layout, 3.40/2.88 and 3.20/2.91 in the "best" layout | Only in part. See weakness 2 |
| O2A, 512 B, XPM, build 163 | 4.041 shared, 3.98 "best" | Search step |
| 192 and 256 B, copying disabled | PDR 3.67 and 3.31, but 4 of 9 trials at 3.0 Mpps lose more than 0.1% (p.15, over the sizes tested) | Noted, not explained |

**Does the evaluation support the motivating scenario?** In part. The scanner, router and flow-monitor chain is measured, which I appreciate. XPM wins when the scanner reads headers and ties when it reads payloads, which is what a payload scanner is for.

**What I take away for my own work.** A zero-copy interface does not promise a zero-copy path. Test the middle of the size range and not only the ends. Multiply rate by delay and compare it with the buffer pool to see a hidden queue. A loss-limited rate can measure a bad state and not capacity. All four transfer to storage stacks.

## 6. Numbers I recomputed from the printed tables

1. Transfer over copying: 2.00, 1.67, 0.98. They agree.
2. Best layouts, XPM against the better adapter: 512 B −5.0% twice, 1024 B −2.8% and +5.2%, 1518 B +7.9% and +5.2%, 64 B +36.8% and +29.6%. They agree, except that **the 20% end of "20–37%" at 64 B is in no table**. It must come from the third session, which Table 2 leaves out and Appendix Q does not list, although §5 says that every session is reported.
3. Table 3 medians: +6.9% at 1518 B, +2.2% at 1024 B. They agree.
4. Bottleneck model at the loss limit: 2.309 and 1.580 Mpps against 2.308 and 1.575. Ends of the gain at 462 and 578 ns. They agree.
5. Lead with added work: 9, 9 and 21% over the better adapter. The quoted 25% is over the worse one, while the rest of the section uses the better one.
6. Cycles per packet times rate (Table 21, 1.312 Mpps), divided by polling cores: 3.12, 3.09 and 2.99 GHz for XPM, dedicated and fused. This is the clock. The metric counts polling cores and not work.
7. Little's law at 192 B: 32,768 frames at 2.13 Mpps give 15.4 ms against 15.3 to 15.8 measured. They agree.

## 7. Strengths

1. The driver finding is real performance analysis: a one-byte intervention and a flag intervention (Table 5), a latency signature that fits Little's law, a controlled exit experiment (Fig. 6), and the same effect in a program that is not theirs.
2. Honesty. The paper says where a fused adapter is better, that kernel bypass is faster, that recovery is not unique, and that the shorter outage is a polling interval. Table 13 marks about a quarter of its expectations as failed.
3. The main system comparisons are interleaved and repeated, and Table 3 shows the session where XPM loses by 51%.
4. The ownership protocol is described precisely enough to reimplement.
5. The evaluation does include the motivating chain and a clear rule for choosing a handoff.

## 8. Weaknesses, most important first

1. **The central comparison does not give the adapters their budget (§6.1, Table 2).** XPM polls nine cores, the fused adapter five and the dedicated one seven. Interrupt placement is the paper's own main bottleneck: a second interrupt core gives XPM with its classifier at least 41% at 64 B and 21% at 1024 B (App. K). The adapters have spare cores and were not given one. XPM also had eight candidate layouts against five. A 5 to 8% lead, or "CPU time more than speed", cannot stand until this is run.
2. **The leads are about the size of the measurement step, and the "best" layout is best by another metric.** §5 says XPM's loss-limited rate moves 9 to 15% between sessions at 1024 and 1518 B. Searches mostly resolve 1 to 6% and step back 5 to 10% after a failed group. The 512 B deficit and the first 1024 B result follow such a step. Layouts were chosen by saturated rate but are reported by loss-limited rate: at 64 B both adapters confirm less in their "best" layout (2.88 to 3.40 Mpps) than in the shared one (3.724). XPM's 20 to 37% lead there is partly this choice, and the text does not say so. No interval is given for any lead.
3. **The copying baseline may be weak (Table 2, App. F, App. H).** "Doubles" is measured against the authors' own single-thread copy, which spends 495 ns per 1518 B packet while memcpy takes 271 ns in their test. It slows as load rises (2.02, 1.64, then 1.45 Mpps), and in the best layout at 6.0 Mpps offered it falls below 0.01 Mpps, for reasons called "open". No layout was searched for it. I do not know whether I am seeing the cost of a copy or of this implementation.
4. **The case for the second runtime is thin.** §1 concedes that an existing AF_XDP program must be ported in both designs. Then the adapter costs the same kind of port, runs at about the same speed, uses about half the cores, and recovers with a 142-line watchdog in a similar time once it polls as often as XPM (102 against 81 ms). What is left is "they must keep their interface" (§6.1), but this is XPM's own interface, and no third-party program is ported to show the saving. The cycle ratio is a count of polling threads (section 6, item 6), which §7 half admits, so it also does not tell us whether XPM could run on fewer cores.
5. **The headline uses the XDP program that removes the reason to use AF_XDP (§2, §6.1, §6.4).** §2 targets hosts that rely on XDP programs, and notes that the card's own DPDK driver already coexists with Linux. The winning results need a program that only redirects. With the inspecting program XPM is 10% behind at 1518 B, and no 64 B rate could be confirmed. That comparison is itself unmatched, because the adapters kept their redirect program. A mixed chain over the faster DPDK driver was not built, and the paper says that it might win everywhere.
6. **Large adapter losses with added work are unexplained (App. S, Table 17).** The main text reports "75% more with 200 ns of added work" with no warning. Only Appendix S says that the adapters' loaded function takes 185 to 196 ns more than intended, for unknown reasons, and that they deliver 28 to 31% less in overload than they confirm. At the loss limit the lead is 9%.
7. **The models explain less than §4 suggests.** Eq. 2 past the knee is almost only the imposed work, as Appendix M says. Eq. 3 has two fitted times with no known cause, and a neighbour with the same segment count predicts nearly as well (1.4% against 1.0%). The interrupt model ties with a constant.
8. **Scope.** One host, one NIC family, one queue, and one or a few boots of each kernel build. Between three builds of one kernel version, XPM with its classifier goes from ahead of both single-runtime baselines to behind and back, and the cause is open. This limits every ranking in the paper.
9. **Failure tests are gentle.** All reported kills are at 0.5 or 1.0 Mpps, far below capacity. The matched comparison kills only the first function. The transition counts from the validation builds are never given. A crash of a native function stops everything.
10. **Claims without visible data.** "The p99 RTT of the two is within 2% at every size" (§6.1) has no table, load or sizes.

## 9. Questions for the authors

1. What do both adapters sustain with the second interrupt core that they have room for?
2. What does XPM sustain on five and seven cores, with threads merged?
3. Where is the third best-layout session, and what are its rates at all sizes?
4. Where do the other 224 ns of the copying crossing go, and what does copying reach after its own layout search?
5. Why does a trivial function cost the adapters 185 to 196 ns more once work is added?
6. Did the validation builds ever count an illegal transition, and over how many packets?
7. How much code does it take to port one public AF_XDP program to XPM and to mbufs?
8. Can the adapters load the inspecting program, so that the 10% is a matched comparison?
9. Does recovery hold when the killed chain is saturated or in the slow copying state?

## 10. Fixes most likely to raise the score

1. Run both adapters with split interrupts, and XPM on equal core counts. Report rate against cores used. (C4, C1)
2. Tune and explain the copying baseline, including the stall. (C4, C5)
3. Port one existing AF_XDP program both ways and report lines changed and rate. (C1, C2)
4. Choose layouts by the metric that is reported, list all three sessions, and give a session-level range for every lead in the abstract. (C4)
5. Lead with the driver finding and confirm it on a second NIC or kernel series. (C2, C5)
6. Add one figure of rate against CPU cores for all systems, and one table for recovery. Move the history of the models to an appendix. (C6)
7. Add the missing conditions to abstract sentences 12, 15, 19 and 20. (C6)

## 11. Desk checks

| Check | Result |
|---|---|
| D1 | The body ends on p.20. Appendices add 15 pages (p.23 to 37) with data that the body relies on. Pass if appendices are outside the limit, which I could not confirm from the paper |
| D2 | Pass. No names or identifying links seen |
| D3 | Pass. §5 names the tools and the tasks |
| D4 | Not checked. I had no web access. Nothing looked invented |
| D5 | Incomplete in the PDF. §5 lists the contents of a "planned" package but not where it will be released |
| D6, D7 | Cannot be seen from the PDF |

I list no confirmed failure. D1 and D5 need the authors' attention.

## 12. Recommendation

Borderline. I would argue for a resubmission. The driver study is a good SIGMETRICS result and the candour is rare. The system comparison needs the missing adapter configuration before I could defend its conclusion in discussion.

## 13. JSON

See `outsider.json`, repeated here.

```json
{
  "rubric_version": "1.0",
  "paper_commit": "ed3032be",
  "reviewer": "non-specialist SIGMETRICS reader",
  "wrote_any_part_of_paper": false,
  "confidence": 2,
  "scores": {"C1": 3, "C2": 3, "C3": 3.5, "C4": 3, "C5": 3.5, "C6": 3, "C7": 3},
  "evidence": {
    "C1": "Section 1 argues the need and says existing AF_XDP programs must be ported either way; the motivating chain (Section 6.2, Real NFs) gains 12 to 19% over adapters with a 64 B scan and about 1% in overload with a full scan",
    "C2": "Section 8 credits CNDP with shared UMEM, fixed headers and home pools; new are permanent mbufs for ONVM secondaries, cross-runtime recovery, and persistence of the known driver copy path (Section 6.3.1)",
    "C3": "Sections 3.2 to 3.4 and Fig. 3 are precise; kill trials in Sections 6.1 and 6.6 all recover but at no more than 1.0 Mpps; no validation-build results reported",
    "C4": "Tables 2, 3, 6, 13 and 20 show interleaved, repeated, disclosed comparisons; Section 6.1 denies the adapters a second interrupt core, and the copying baseline is untuned and stalls (Appendix H); one host and NIC",
    "C5": "Table 5 intervention and Fig. 7 explain the driver slow state, also seen in xdpsock and the fused adapter; Eq. 2 held-out within 1.8% (Appendix M); Eq. 3 untested at new counts; Appendix B model ties with a constant",
    "C6": "Clear abstract background and introduction (p.1-2); non-expert loses the thread in Section 6.1 (p.10-12), Section 6.3.1 (p.15-17) and Table 13 (p.27-29)",
    "C7": "Failed expectations and contrary sessions reported (Table 13, Appendices E, Q, S); artifact only planned (Section 5) and not available to me"
  },
  "caps": [],
  "desk_failures": []
}
```
