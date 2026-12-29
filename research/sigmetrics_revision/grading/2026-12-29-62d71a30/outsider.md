# Review: XPM, Zero-Copy Interoperability for Heterogeneous Network Function Chains

Rubric version 1.0. Paper commit 62d71a30. Reviewer: non-specialist SIGMETRICS reader (performance evaluation of storage and distributed systems; AF_XDP, DPDK and OpenNetVM known only by name).

**Involvement.** I wrote no part of this paper and had not seen it, or any review of it, before.
**Basis.** I worked from the PDF and its extracted text only. I did not open the data, scripts, history or earlier reviews. Where I say "recomputed", I recomputed from numbers printed in the paper's own tables, not from raw data.
**Confidence.** 2 of 5. High on methodology and readability, low on whether the closest networking systems are described correctly.

## Summary

XPM is a manager process that lets packet functions written for OpenNetVM (separate processes on DPDK) and functions written to XPM's own AF_XDP callback interface work on the same packet buffers, by passing ownership of a buffer and not its bytes, and by reclaiming the buffers of an OpenNetVM function that dies. The evaluation asks what limits such a chain: a "zero-copy" NIC driver that silently starts copying 128 to 256 byte frames under backlog and stays slow, the cost of a copy relative to the slowest function, and the CPU time of a second runtime. XPM is a few percent faster than running everything inside OpenNetVM, at about twice the CPU of the fused variant, and it recovers from a killed OpenNetVM function where stock OpenNetVM does not.

## Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem and significance | 3.0 | The need is argued ("operators may want", §1), with no user, trace or deployment. In the paper's own example chain (scanner, encryptor, monitor) XPM equals both adapters and copying at 1518 B, and leads the adapters by 9.5% at 64 B in one session (§6.2, Tables 15, 16). Recovery does work in that chain (§6.6). |
| C2 Novelty | 3.0 | §8 credits CNDP with the shared region, fixed buffer headers and home-pool return, and [15, 23] with the driver copy and its workaround. New: permanent mbufs for OpenNetVM processes, ownership recovery across both runtimes, and the evidence that the slow driver state persists (§6.3.1). |
| C3 Design and correctness | 3.5 | Precise states and invariants (§3.2, Fig. 3), 20 of 20 hardware kills with balanced audit (§6.6, Table 8), 5,000 fixture attempts. Kills only at 64 B and at most 1.0 Mpps, a quarter to a third of capacity; the deferred-drop recovery is tested against a model of the manager. |
| C4 Evaluation soundness | 3.0 | Headline claims have support and the gaps are disclosed, but: one host, one NIC, one queue; three kernel builds that reorder the systems (§6.4, Table 18); the 8 to 9% is one session, and the largest lead of all sessions at three sizes (Table 3); no mixed chain over the fastest driver. |
| C5 Modelling and insight | 3.5 | The driver copy is shown by intervention (one byte more, or the flag, Table 5) and also appears in xdpsock and the adapter. Equation 2 predicts a new size well (Fig. 5 left, App. L). Equation 3 and the interrupt model fail on new sizes (Table 13, Table 10). |
| C6 Presentation | 2.5 | Two papers in one; about 25 numbers in the abstract; four findings in the introduction against three in the abstract; same-configuration rates that differ, some with "we have not explained this" (§6.2, §6.4, App. P). |
| C7 Reproducibility and integrity | 3.0 | Disclosure is outstanding (Table 13 lists 12 held and 12 failed expectations). The artifact is "planned" (§5), with no location given. |

Weighted total: 0.45 + 0.60 + 0.35 + 0.75 + 0.525 + 0.25 + 0.15 = 3.075, which rounds to **3.1 (borderline)**.

## Caps

None applied.

- **K1, K2:** no sign of either. The printed ratios I recomputed match (see below), and results against the system are in the body.
- **K3, considered and not applied.** The closest case is "On chains of one kind it leads FLASH ... by 6–25%". FLASH was measured only as a single forwarder (§5, §6.4, Table 6, "1 native NF"), and XPM runs a single native function inline in its receive thread (§3.6). There is no FLASH chain in the paper, and the abstract does not say so. The wording is wrong for FLASH and must change. I do not cap because it is a secondary comparison, the OpenNetVM half does include a four-function chain, and the table and text state the condition plainly. A colleague could reasonably argue the other way.
- **K4 not applied.** The obvious strongest baseline, a mixed chain inside OpenNetVM on the NIC's DPDK driver, is missing, but §6.4 says so and says it could beat everything measured.
- **K5 not applied.** No criterion is at 2.0 or lower.

## Can an outsider state the problem, idea and result from the abstract and introduction?

- **Problem:** yes. Two families of packet functions keep buffers in different formats and pools, so chaining them means copying, or agreeing on who owns and frees each buffer.
- **Idea:** yes, after the introduction. One manager owns all buffers; each buffer has a permanent descriptor in both formats; crossing changes the owner. From the abstract alone I did not realise that "in-process" means native functions live inside the manager, so that an existing AF_XDP program cannot be used as is and a crash of one stops everything.
- **Main result:** only from one sentence on page 2 ("XPM is therefore not the fastest way to forward packets. It is useful when ..."). The abstract has no such sentence. It gives three findings with many numbers, and the first is about an NIC driver and not about XPM.

## Abstract, sentence by sentence

| # | Sentence (shortened) | Clear? | Supported by the body? |
|---|---|---|---|
| 1 | Operators may want to chain two kinds of NF | Yes | Argued only (§1, §2) |
| 2 | OpenNetVM runs each NF as a DPDK process | Yes | Yes (§2) |
| 3 | AF_XDP delivers to user space, NIC keeps its kernel driver | Yes | Yes. But §2 and §6.4 say the fast DPDK driver also leaves the kernel driver bound on this NIC, so this is not a distinguishing advantage here |
| 4 | A mixed chain must copy or track ownership and reclaim | Yes | Mostly. The paper's main baseline does neither: it ports the native functions |
| 5 | XPM lets compatible NFs, rebuilt from unmodified source, share buffers | Partly: "compatible" and "in-process" hide the limits | Yes (§3.2). Functions that need shared lookup tables are excluded |
| 6 | It transfers ownership instead of payload | Yes | Yes |
| 7 | We ask what limits such a chain with one queue per port | Yes | Yes |
| 8 | A zero-copy driver can still copy | Yes, and memorable | Yes (Table 5) |
| 9 | mlx5 copies 128 to 256 B frames, costing 25 to 61% of saturated rate | "Saturated rate" and "mlx5" undefined | Yes for the redirect program. With the classifier it is 0 to 49% (§6.3.1); not said |
| 10 | At 192 and 256 B the state outlasts the overload until a buffer pool has drained | Partly | Yes when load falls below the slow rate (11 of 12 trials). Above it, none of 9 trials recovers in 8 s. That stronger half is missing |
| 11 | Avoiding a copy pays only up to about 600 ns of work at 1518 B | Yes | Under overload (578 ns). At the loss limit, the paper's own formula with the Table 2 copying rate gives 1/2.021 Mpps − 33 ns = 462 ns, and Table 2 shows no gain at 600 ns |
| 12 | Transfer doubles the rate, adds two thirds with a header scan, nothing with a full scan | Yes | Yes (4.042/2.021; 3.026/1.814 = +66.8%; 1.488 against 1.516). 1518 B, one session. These are loss-limited rates, while sentence 11 uses overload rates |
| 13 | The second runtime costs CPU time more than speed | Yes | Yes |
| 14 | With a redirect-only program, 8 to 9% more than adapters in the latest session, up to twice the cycles | "Redirect-only XDP program" undefined | Yes, and "latest session" is stated. Not stated: it is also the largest lead of all sessions at 64, 1024 and 1518 B, the median at 1024 B is 2.2% (Table 3), and what the failing trials guarantee is 3.1% (§6.1) |
| 15 | On chains of one kind it leads FLASH and OpenNetVM over AF_XDP by 6 to 25% | FLASH undefined | **Misleading for FLASH**: one function only, never a chain. The 25% comes from that cell. For OpenNetVM supported, one session, with three of four leads equal to one search step (§6.4) |
| 16 | With a program that inspects packets, these orders change with the kernel build | Cryptic | Yes, but it does not say that XPM then loses by 10 to 29% (Table 18) and 18 to 36% (§6.1) |
| 17 | OpenNetVM on the NIC's DPDK driver is 1.7 to 2.1× as fast | Reads as if it continued the setup of 14 and 15 | **Comparator missing**: it is against the slower classifier on the older kernel. §6.4 reports 2.1× and 1.9×. The 1.7× appears nowhere in the body; I could only rebuild it from Appendix R (5.512/3.234). Against the redirect program of Table 6 it would be 1.7× and 1.2×, across builds. The error is against the authors, but the number is not traceable |
| 18 | XPM recovers every buffer and resumes in all 20 trials, 52 and 95 ms | Yes | Yes (§6.6), at 64 B and at most 1.0 Mpps |
| 19 | The adapters resumed in none of 27 | Yes | True, but the stock manager has no check for a killed process at all, some replacements were refused for reusing an ID or core, and §6.1 says the same protocol could be added to an adapter. This tests a missing feature, not a design limit |

## Recomputed from the printed tables

| Claim | Recomputed | Agrees |
|---|---|---|
| Lead over adapters 8 to 9% (Table 2) | 8.5, 8.5, 8.6, 8.5% | Yes |
| At least 3.1% (§6.1) | 4.042/3.92 = +3.1% | Yes |
| Transfer against copying ×2, +65%, +17%, +5.6% | 100.0, 65.0, 17.3, 5.6% | Yes |
| 25 to 61% driver loss | 3.01/4.00, 1.56/4.00: 24.8, 61.0% | Yes |
| Table 6 leads | 12.5, 25.0, 6.2, 6.3, 14.8, 6.3% | Yes |
| 1.9× cycles | 21.4/11.4 = 1.88; 28.0/14.9 = 1.88 | Yes. Against the dedicated adapter it is 1.3× (Table 20), which the text does not mention |
| Crossover 578 ns | 1/1.636 − 33 = 578; from Table 2, 462 | Overload only |
| Bypass 1.7 to 2.1× | §6.4 gives 1.9 and 2.1 | 1.7 not in the body |
| Table 13 | 12 held, 12 failed | The text never gives this count |

## Same configuration, different numbers

1. **O2A, classifier, 1518 B:** 3.69 Mpps on build 138, 2.62 to 2.90 on 149 (§6.2, "which we have not explained").
2. **O2A, classifier, 128 B, same day (19 December):** 2.953 in Table 14, 2.417 in Table 19. An 18% gap, "we have not explained this difference". That is more than twice the headline lead.
3. **XPM redirect, 64 B:** 1.76 on 19 December, 3.6 to 4.0 otherwise (Table 19). Explained by one failed short trial. This shows how fragile the search is.
4. **One OpenNetVM function, classifier, 1024 B:** 27% behind the baseline on build 149, 4% behind on 163 (Tables 18, 6). Unexplained.
5. **O2A, redirect, 1518 B, build 163:** 4.042 and 2.021 in Table 2, but 3.986 and 2.004 in §6.2. Small, but the text does not say these are two searches.
6. **Table 5 against its text:** the disabled flag "confirms" 3.31 to 3.67 Mpps, while 4 of 9 trials at 3.0 Mpps lose more than 0.1%. Disclosed, but it means the loss-limited rate is not a repeatable quantity here.

## Strengths

1. **The driver finding.** An intervention as small as one byte removes the effect, the same behaviour shows up in an unrelated forwarder and in the adapter, and rate times p99 delay lands on the buffer-pool size. The follow-up that steps the load down within a trial (Fig. 6) is the right experiment.
2. **Unusual honesty.** Failed expectations, contradictory sessions, search artefacts and places where simpler designs win are all printed. Table 13 should be more common in our field.
3. **A usable rule for copy against transfer,** checked with synthetic work and then with a real scanner (Fig. 5).
4. **The ownership protocol is precise** enough that I could follow it without knowing DPDK, and the buffer audit is a strong check.
5. **Limits of the claim are stated plainly** in §1 and §7: not the fastest, one host, trusted code.

## Weaknesses, most important first

1. **The ranking of systems depends on an unexplained kernel effect, and the headline rests on one session on the newest kernel (§6.1, §6.4; Tables 3, 6, 18).** With XPM's inspecting program the order against FLASH and OpenNetVM goes from ahead (138), to 10 to 29% behind (149), to between 4% behind and 19% ahead (163). Against the adapters it was 18 to 36% behind on 149. Each build is "one or a few boots". Table 6 is one session, and the redirect program was never run against FLASH or OpenNetVM on another build. The abstract's 8 to 9% is the largest lead in Table 3 at three sizes. Because the search grid is coarse, 3.724 and 4.042 repeat at four frame sizes, so these are two grid points and not four independent measurements. I would accept "XPM is not slower"; I would not accept a percentage.

2. **The motivation and the measured configuration do not match (§2, §6.1, §6.2, §6.5).** AF_XDP is justified by XDP programs and by sharing the host with Linux. The speed lead uses the program that inspects nothing and sends every packet to user space. The loss-limited rate of the inspecting program in the mixed chain was not measured on the new kernel. When XPM is overloaded, TCP on the same interrupt core drops from 16.5 Gb/s (XPM off) to 0.18 or 42 Mb/s (Table 11). The paper says the fast DPDK driver coexists with the kernel driver, is about twice as fast, and that a mixed chain over it "could outperform every mixed chain we measured" (§6.4). So a reader asks why not port the native functions and use that. In the example chain of the introduction, the handoff and the design do not matter at 1518 B.

3. **The recovery comparison is 20 of 20 against a system without the feature (§6.1, §6.6).** Stock OpenNetVM has no crash detection. The two sides differ in kernel, in how the process is stopped (half of XPM's trials use SIGTERM; the adapters' were killed), and in who restarts it. In the nine trials where the replacement was accepted, it got no packets because a hash field is unset, which looks like a small fix. The interesting question is what recovery costs once an adapter has a supervisor, and whether a second runtime is needed for it. The paper concedes it is not. In the other direction XPM is worse: a native function crash stops everything.

4. **Comparisons with FLASH and with kernel bypass are not what the abstract suggests (§6.4, Table 6, App. R).** FLASH is a chaining framework tested without a chain, against XPM's inline special case. Appendix M shows XPM itself drops from 4.67 to about 4.2 Mpps when it goes from one native function to two. Cores used per system are not given for Table 6, although §7 says cycle counts must come with a core budget. The bypass ratio uses XPM's slowest configuration.

5. **The explanatory model is thinner than its billing (§4, §6.3.1, App. B, K).** Equation 2 past the knee mostly returns the busy-wait time that was inserted, as Appendix L admits. Equation 3 was written after the data, only four points test its copying term, and it failed by 23 to 36% on new sizes. Its replacement failed at three of five usable sizes. The interrupt model does no better than a constant. The mechanism behind the copy cost remains unknown (App. K). What survives is a good causal diagnosis and one simple rule.

6. **The copy baseline is not described (§6.2).** One 1518 B copy costs about 580 ns, or 22 ns per cache line (App. K). To someone who tunes storage paths that is slow, near one uncached memory access per line. The paper does not say what copy routine is used, whether it prefetches, whether the source is cold because the interrupt core sits on another NUMA node, or whether a second core could share the work. Both "transfer doubles the rate" and the 600 ns rule scale directly with this number.

7. **Narrow workload (§5, §7).** One queue per port on a 100 GbE card, 56 flows, fixed frame sizes, one direction for all comparisons (the other, A2O, is 18% slower and measured once on the oldest kernel). The driver finding begs for a mixed-size trace: how often does real traffic enter the slow state? Interrupt placement alone is worth 41% (§6.3.2), and all comparisons use the worse layout.

8. **Statistics.** Rates are medians of five trials that all had to pass, so any spread is conditioned on success. There are no intervals on headline ratios. The drain times of §6.3.1 are given as medians only, which hides the slow 0.90 X trial of Figure 6 (about 660 ms against a median of 245).

9. **Two papers in one.** An interoperability system, and a study of a driver copy path that needs no interoperability at all.

## Where I got lost

| Page | Where | What happened |
|---|---|---|
| 1 | Abstract | "redirect-only XDP program", "FLASH", "mlx5", "adapters", "saturated rate" are used before any definition |
| 3 | §2, AF_XDP paragraph | XSKMAP, NAPI poller, softirq and IRQ affinity in three sentences. SR-IOV, KNI and TAP are never explained |
| 5–6 | §3.3 | "An empty Fill slot can mean the driver prefetched the frame." I did not know what problem this section solves. One motivating sentence would fix it |
| 7 | §3.4 | Deferred against non-deferred drop, and which build has which, is told out of order. I still do not know whether the 20 hardware trials used the deferred-drop library |
| 8–9 | §4 | "The two calibrated hypotheses" are not introduced until Appendix L (H1 to H3) |
| 9–10 | §5 | Campaign, session, build, survey, confirmation, bracket, back-off. Necessary, but too much at once |
| 10–11 | §6.1 | "the lead is 9–25%, or 9–14% without the 10% steps that three adapter searches took after one or two failed trials, and at least 3.8%". Read four times |
| 11 | §6.1 | "We had registered that XPM would not trail" uses "registered" in the sense of pre-registration, first explained on page 25 |
| 13 | Fig. 5 right | "The line shows what we expected of copying" needs the text on the next page |
| 14–16 | §6.3.1 | Clear until "The cost is per descriptor", then segments, blocks, lines and descriptors with three different rounding rules |
| 17–18 | §6.4 | Which kernel, which program, which rate. I needed Table 1 open beside me |
| 23–24 | App. B | Could not follow which demands were wrong and which numbers replaced them |

**Tables and figures.** Table 1 is the most useful page aid. Table 2 is clear, and its last column is a good idea. Table 3 is honest and readable. Figures 1, 3, 5 (left) and 7 work. Figure 2 needs DPDK knowledge. Figure 6 is a good experiment but does not match its text: one of the three 0.90 X curves (same colour as the other two) ends near 660 ms, about 4.3 times the predicted 152 ms, inside the 0.95 X group. §6.3.1 gives only the median, 245 ms, and Table 13 gives "1.5–3.5 times the expected". Figure 8 at printed size is a cloud of points. Table 6 should have a "cores used" column.

**One message?** No. I count at least three: ownership can span two runtimes; a zero-copy driver may copy and get stuck; loss-limited rates and cycles per packet mislead on polling systems. The introduction lists four findings, the abstract three, the contributions three, and the lessons three, and these lists differ.

## What I would take away for my own work

- Multiply rate by tail delay and compare with the buffer pool. If they match, the system is in a stuck state.
- A loss-limited search reports the slow state if one exists, so search with and without the trigger.
- On polling systems, cycles per operation counts cores.
- These lessons are worth more to this community than the 8%, and they get half a page (§7).

## Desk checks

| Check | Result |
|---|---|
| D1 | Technical content ends exactly on page 20. Twelve pages of appendices follow the references (pages 23 to 34). I cannot tell from the PDF whether these are allowed; confirm |
| D2 | Pass. No identifying text found in the PDF |
| D3 | Pass (§5, "Use of generative AI") |
| D4 | Not verified, since I used no outside source. Nothing looks invented |
| D5 | Fail as written. §5 says what the "planned artifact package" contains, but not where or when it will be available |
| D6, D7 | Cannot be checked from the PDF |

## Questions for the authors

1. What differs between builds 138, 149 and 163 for programs that read the packet? Without an answer, which kernel should a reader believe?
2. What is the loss-limited rate of the mixed chain with the classifier on build 163? Only overloaded rates are given.
3. How does XPM compare with FLASH on two and four native functions, with cores reported?
4. If the packet hash is set and a supervisor restarts the process, does an adapter recover? How many lines does that take?
5. How is the copy implemented, and what is the crossover with prefetching or a second copying core?
6. Did the 20 recovery trials use the deferred-drop library and the same binary as the throughput results?
7. How often does a mixed-size trace enter the slow driver state?
8. Where does 1.7× in the abstract come from?
9. In Figure 6, why does one 0.90 X trial take about 660 ms, and is Table 13's "1.5–3.5 times" a range over trials or over medians?

## Fixes most likely to raise the score

1. **C4:** freeze one kernel, rerun Tables 2, 3 and 6 in at least three sessions with both programs, and report intervals or guaranteed bounds. Add two- and four-function FLASH chains and a cores column.
2. **C1:** show the benefit in the introduction's own scenario, or change the scenario to the header scanner and router chain where XPM wins. Use the inspecting program, since that is the reason for AF_XDP.
3. **C5, C2:** lead with the driver finding and the measurement lessons, add a mixed-size workload, and cut Equation 3 to what survived.
4. **C6:** state the page 2 sentence ("not the fastest ... useful when") in the abstract, halve its numbers, say "a single FLASH forwarder", and name the comparator of the bypass ratio. Move build and session bookkeeping out of the running text.
5. **C3:** repeat the kills near capacity and at 1518 B, and give an adapter a minimal supervisor as the baseline.
6. **C7:** give an anonymous artifact link.

## JSON

See `outsider.json`.
