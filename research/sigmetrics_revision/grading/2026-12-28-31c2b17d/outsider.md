# Review: XPM: Zero-Copy Interoperability for Heterogeneous Network Function Chains

- Reviewer role: non-specialist SIGMETRICS reader (performance evaluation of storage and distributed systems)
- Paper version: 31c2b17d, 28-page PDF. Rubric 1.0.
- Involvement: I wrote or edited no part of this paper.
- Confidence: 3 of 5. I am confident about the measurement method, the statistics and the modelling. I am not confident about how new the mechanism is within AF_XDP and DPDK.
- **Materials: I worked from the paper only** (PDF, extracted text, rendered pages). I did not open the data, the repository, earlier reviews or the web. Every recomputation below uses numbers printed in the paper, so it checks consistency and not the raw data.

## 1. Summary

XPM is a user-space manager that lets network functions (NFs) built for OpenNetVM and NFs written over Linux AF_XDP sockets hand packets to each other without copying. It gives every buffer one permanent DPDK descriptor, one owner at a time and one home pool, and it reclaims the buffers of an OpenNetVM NF that dies. The measurements say that the kernel receive path, not the sharing, limits simple forwarding; that the mlx5 driver silently copies frames of up to 256 B under backlog and loses up to 62% of capacity; and that sharing beats copying only for large frames and light NFs, while simpler designs match it with about half the polling cores or beat it on rate.

## 2. Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem and significance (15%) | 2.5 | §1 says an operator "may want" to mix the two kinds; no user, survey or deployment is cited. On the chain that "matches our motivating example" transfer gives no capacity gain (Table 6), and the adapters were not run on it (§6.2). Recovery is exercised on that chain (10 of 20 trials, §6.6), so the case is not empty. Anchors 2 and 3 both partly fit. |
| C2 Novelty (20%) | 3.0 | §1 and §8 credit CNDP with the shared region, fixed per-frame header and home-pool return. What remains is permanent DPDK mbufs for ONVM processes plus cross-runtime recovery: a new combination with a capability no compared system has. §6.1 concedes that the recovery protocol "could be added to an adapter". The slow driver path and its workaround were already reported [15]; the explanation of its persistence is new but only inferred. |
| C3 Design and correctness (10%) | 3.5 | Explicit states and two invariants (Fig. 3, §3.2), boundary contract, transition checks in validation builds, 20 hardware kills and 5,000 randomised fixture attempts (§6.6), clear fault model. Below 4 because every kill is at 64 B and 0.5 to 1.0 Mpps, none in the backlog state that §6.3.1 says holds the whole pool, and the fixture uses a model of the manager. |
| C4 Evaluation soundness (25%) | 2.5 | Many baselines, repeated adapter and copying sessions and unusually full disclosure (anchor 3). But the headline 10 to 29% deficit compares XPM's classifier with baselines on a redirect program (Table 9) and reverses an earlier result, after an unexplained 19 to 23% fall in XPM's own rate (§6.4). That is anchor 2's "unmatched, unstable". The confirmed-rate metric has noise as large as several effects (Tables 3, 4, 17). One host, one NIC family. |
| C5 Modelling and insight (15%) | 3.0 | The copy path is shown causally by intervention: one extra byte or one flag removes it (Table 7). The models work narrowly. The registered interrupt model does not beat a constant (10.8 against 9.0%, 29.2 against 28.1%, App. B). Equation 3 was fitted afterwards and tested on two informative sizes. The held-out knee test has one informative point (§6.3.3). |
| C6 Presentation (10%) | 2.5 | The introduction is honest and readable, and an expert can follow the rest. I lost the thread on pp. 5 to 7, 9 to 10, 12, 15 to 17 and 23 to 24. The same configuration has several rates, and the authors say more than once that they cannot explain the difference (§6.4, App. I). Table 1 and Table 8 appear to disagree. |
| C7 Reproducibility and integrity (5%) | 3.0 | Disclosure of failures and negative results is excellent (Table 13, App. I, App. J). The artifact is only "planned" (§5), with no location. |

Weighted total 2.8. Verdict: weak reject.

### Caps

**None applied.** Those I considered:

- **K2:** no. Every abstract number that I could recompute agrees with the body, and the paper reports results against itself.
- **K3:** closest candidate. The abstract says that replacing the classifier raises the rate "by about 35%, to 4.14 million". It omits two conditions. (a) The kernel build: the classifier saturated at 3.79 to 3.82 Mpps on the earlier kernel and 3.06 to 3.08 on the later one, unexplained (§6.4), and the redirect program was run only on the later one (Table 1). Against the earlier classifier rate, 4.14 is only 8 to 9% higher. (b) Both ports' interrupts share one core; giving one its own core takes the *classifier* to 4.26 Mpps at 64 B (§6.3.2). Both conditions change the size of the effect, but both support the qualitative claim that the kernel path is the limit. I therefore call the sentence incomplete, not materially misleading. Another reviewer could reasonably apply K3. One clause in the abstract would remove the risk.
- **K4:** no. A mixed chain over the NIC's own DPDK driver is probably the strongest baseline. It is missing, but §6.4 says so and says it could win.
- **K5:** no. No criterion is at 2.0 or lower.

## 3. Reading as an outsider

**Can I state problem, idea and result from the abstract and introduction alone?** Yes for problem and idea. The result takes effort, because the abstract reports about ten findings with equal weight and has no sentence that ranks them. I built the main message from "XPM is therefore not a faster way to forward packets" on p. 2. Something that direct belongs in the abstract.

**Does the paper have one message?** No, it has two. Paper A is an interoperability and recovery system. Paper B is a measurement study of an AF_XDP path and a driver that copies. Paper B is the better SIGMETRICS paper, but the title, the abstract opening and all of §3 sell Paper A. Paper A's own evidence is mostly that simpler designs match it.

**What would I take away for my own work?** Three useful things, all in §7: test intermediate request sizes, because the usual extremes hide a mode switch; multiply rate by delay and compare the result with the buffer pool; never report cycles per operation for a polling system without the core budget. I would cite the paper for the first two.

### Abstract, sentence by sentence

| # | Sentence (short form) | Clear? | Supported by the body? |
|---|---|---|---|
| 1 | Operators may want to combine two kinds of NF | Yes | Argued only (§1). No evidence of demand |
| 2 to 4 | What OpenNetVM and AF_XDP are; different descriptors and pools | Yes, good for outsiders | Yes (§2) |
| 5 | Must copy or track ownership, return and reclamation | Yes | Yes (§3.2). The option of not keeping both, which the adapter takes, only appears ten lines later |
| 6 | XPM lets compatible NFs share buffers on a stock kernel | Mostly; "compatible" and "in-process" carry a lot | Yes (§3.2, §3.6). Four example NFs admitted |
| 7 | Permanent descriptor, home pool, ownership transfer, reclaim | Yes | Yes (§3, §6.6) |
| 8 | One host, one queue per port | Yes | Yes. Should add "one core for both interrupts" |
| 9 | The kernel's XDP path limits the rate when NFs only forward | Yes | Yes for this layout (Fig. 6, Table 8). But a four-NF ONVM chain on the same kind of kernel path delivers 4.6 Mpps against 4.14 (§6.4), so XPM's design also costs something |
| 10 | Redirect-only raises it by about 35%, to 4.14 Mpps | "Our classifier" is not introduced | Number yes (4.14/3.06 = 1.35). **Conditions missing:** later kernel, shared interrupt core |
| 11 | Frames of 128 to 256 bytes meet a second limit | Yes | With the redirect program. With the classifier, 128 B shows no loss (3.11 against 3.06 to 3.09, Table 2) |
| 12 | mlx5 copies these frames when transmissions back up; up to 62% | Yes | Yes (Table 7, Fig. 5). My recomputation gives 61 to 62% |
| 13 | Backlog grows to the whole pool, so the slow state lasts as long as the load | Yes | **Partly.** Delay evidence is for 192 B only, uses p99 and not mean delay, and "we did not sample the queues or lower the load within a trial" (§6.3.1). "Indicate" is fair for the first half. The second half is stated as a consequence and was never tested |
| 14 | Disabling the copying avoids it | Yes | Yes (Table 7) |
| 15 | Sharing pays off only in some chains | Yes | Yes. It depends on frame size as much as on chain type: at 64 B copying is equal or ahead (Table 4) |
| 16 | 38 to 39% more 1518-byte packets; no more when encryption limits | Yes | Yes (Tables 4 and 6). 2.902/2.089 = 1.39 and 2.811/2.040 = 1.38 |
| 17 | An adapter uses about half the cycles; neither leads everywhere | Yes, but the metric misleads | Yes (Tables 2 and 3). The body says that the difference "is the number of cores that poll", and §7 warns against this metric. Say "about half the polling cores" |
| 18 | XPM with classifier 10 to 29% slower, though an earlier campaign had it ahead | Hard; I read it three times | Numbers yes (Table 9). It omits that the baselines ran the faster redirect program, so an outsider will blame XPM's design for all of it |
| 19 | OpenNetVM over the NIC's own driver is about twice as fast | Yes | Yes for one NF with XPM's classifier in one session: 2.1 and 1.9 times, or 1.7 at 1024 B against the rate in Table 9 |
| 20 | 20 kill trials, every buffer accounted for, 92.6 ms gap | Yes | Yes (Table 11). "Accounts for" is a check at shutdown |

I call no sentence false or unsupported. Sentence 13 (second half) is an untested inference. Sentences 10 and 18 omit conditions that change the size or the attribution.

### Terms not defined, or used before their definition

- Never explained: XSKMAP, NAPI, softirq (p. 3); EAL and memzone (p. 3); XSK (p. 7); PAUSE (p. 9); C0 residency (p. 9); memif (p. 20); n-tuple rule (p. 24); skb (p. 25). XDP itself is never expanded in the text.
- Used early: "classifier" and "redirect-only" are in the abstract but explained only in §3.6 and Table 1. "Repaired PMD" is used throughout, and the reader must assemble what was broken from §5. "FLASH" has no gloss in the abstract. "Loss-limited rate", "PDR" and "confirmed rate" are three names for one thing. "The two calibrated hypotheses" on p. 8 are H2 and H3, which appear on p. 16.
- Well explained: mbuf, UMEM, the four rings, A2O and O2A, home pool, saturated trial.

### Where I got lost

| Page | What happened |
|---|---|
| 5 (§3.3) | The refill-debt algebra. I can check it, but not why it matters; no later experiment refers to it |
| 6 to 7 (§3.4) | One long passage covers grace periods, tags, parking, two drop paths and shutdown. I could not tell at first whether the leaking "non-deferred drop path" is in the evaluated system |
| 9 to 10 (§5) | Search rules differ by campaign and by frame size within a campaign. Appendix J is needed to read Table 2 |
| 12 | One sentence explains why Table 2 and Table 4 give 2.624 and 2.811 Mpps for the same chain on the same day |
| 15 | "In a later set of trials ... minimum ratio 0.17" weakens the key evidence on loss location, without saying which trials or why |
| 16 (Table 8) | The same control at 3.20 Mpps loses 0.002% or 5.320%; at 3.50 it loses 2.412, 0.700 or 13.378%. See W3 |
| 17 (§6.4) | XPM falls from 4.21 to 3.234 Mpps and nobody knows why. After this I stopped trusting comparisons across dates |
| 23 to 24 (App. B) | Registered, archived, corrected and post-hoc numbers for one failed model. I needed three readings |

### Tables and figures

- Clear and useful: Figs. 1, 2, 5 and 7; Tables 1, 3, 6 and 7. Figure 5 is the best in the paper.
- Weak: Fig. 4 adds little to the text. The two boxed rows under Fig. 3 look pasted in. Fig. 6 left overlaps three sizes and needs a line for the saturated rate. Fig. 8 is too small for the comparison it carries. Error bars in Figs. 7 and 9 cannot be seen.
- §5 says that ranges give the minimum and maximum, but Tables 2, 3, 4, 7, 9 and 10 show no ranges, and Tables 3, 4 and 9 hold the headline comparisons.

### Do numbers for the same configuration agree?

Often not. These come from the paper only:

| Configuration (Linux build 149 unless stated) | Rates reported (Mpps) | Spread |
|---|---|---|
| Mixed chain, redirect, 64 B, confirmed | 3.62, 1.76, 3.94 (Table 3) | 2.2 times; the low value is explained by one 5 s trial |
| Mixed chain, redirect, 128 B, confirmed | 3.20, 2.19, 3.08 (Table 3), 2.89 (Table 7) | 46% |
| Mixed chain, classifier, 64 B, confirmed | 2.320 (§6.3.2), 2.805 and 2.940 (Table 4), 2.930 and 3.011 (Table 17) | 30% |
| Mixed chain, classifier, 128 B, **same day** | 2.417 (Table 17), 2.953 (Table 4) | 22%; "we have not explained" |
| Mixed chain, classifier, 1518 B, **same day** | 2.624 (Table 2), 2.811 (Table 4) | 7%; explained by a 10% back-off |
| Same chain, earlier kernel | 3.69 (§6.2) against 2.62 to 2.90 later | -21 to -29%; unexplained |
| One ONVM NF, XPM, 64 B | 4.21, then 3.234 (§6.4) | -23%; unexplained |

Compare these spreads with the effects that the paper interprets: 2 to 8% between XPM and the adapters outside 128 B, 10 to 12% against FLASH, 5% at 512 B.

### Does the evaluation support the motivating scenario?

Only for recovery. The scan, encrypt and monitor chain runs at 16 kpps for 1518 B, about 190 Mb/s of payload on a 100 GbE card, because the encryptor uses software AES without hardware instructions. Transfer gains nothing there, the adapters were not run, and no NF was measured between "does nothing" and the encryptor's roughly 1 µs (64 B) to 46 µs (1518 B) per packet. So the evidence for sharing comes from chains of empty forwarders, and the realistic chain shows none.

## 4. Desk checks

| Check | Result |
|---|---|
| D1 length | **Authors must confirm.** Body ends on p. 20. Appendices on pp. 23 to 28 are technical content. The rubric exempts references only; I could not check how the call treats appendices |
| D2 anonymity | Pass on what I saw |
| D3 AI use | Pass (§5) |
| D4 references | Not verified (no web). None looks invented. Several cite live web pages |
| D5 artifact declaration | **Not met in the PDF.** §5 lists a "planned" package with no location. It may be in the submission form |
| D6, D7 | Cannot be checked from the PDF |

## 5. Strengths

1. **Candour.** The paper states where its system loses, reports a failed registered model (Table 13), explains a favourable gap partly by search effort (§6.1) and says what was not run. I rarely see this.
2. **The copy-path study (§6.3.1).** A one-byte change and a one-flag change isolate the cause, and the loss is seen without XPM in xdpsock. The lesson reaches any system tested only at its smallest and largest request size.
3. **A clear ownership design** with explicit states, a stated contract and a fault model that lists what is outside it (§3.2, §6.6).
4. **A broad set of references:** two adapters, FLASH, ONVM over two drivers, and forwarders without NFs.
5. **The added-work experiment (Fig. 7)** shows convincingly that demand measured at low load must not be used in a bottleneck bound for a batching system.

## 6. Weaknesses, most important first

**W1. An unexplained 19 to 23% regression sits under the headline numbers (§6.4, Table 9, abstract).** Between the December campaigns the kernel build changed and XPM's classifier rate fell from 3.79 to 3.82 to 3.06 to 3.08 Mpps (mixed, saturated) and from 4.21 to 3.234 (one ONVM NF). The authors rule out their code and the loss criterion and stop there. The fall flips the ONVM comparison from +3 to +6% to -16 to -29%, and it lowers the denominator of the "35%" claim. A paper about what limits throughput cannot leave its largest shift unattributed. Running both kernels with both XDP programs would probably settle it.

**W2. The one-kind comparison is unmatched (Table 9).** XPM runs its slower classifier and both baselines run a redirect program. In the mixed chain that choice alone costs 26%, as much as nearly the whole gap. The authors have a redirect program and say that they have not run it here. The result cannot say how much XPM costs. The gap to FLASH (10 to 12%) is also within the search's stated resolution (up to 12%) and was 2 to 4% two weeks earlier with another CPU layout.

**W3. The main metric is too noisy for the comparisons made with it (§5, App. J, Tables 2 to 4, 17).** The confirmed rate needs five of five trials under 0.1% loss, so it is close to an extreme value. One trial at 0.12% moves a result by 10%, and one 5 s trial moved another by half. Rules differ across campaigns and across sizes in one table. Repeated values expose the search grid: 3.234 appears three times in Table 9 and 3.758 three times in Table 10, where a forwarder without NFs even confirms less than the four-NF chain does at 64 and 1518 B. No table of confirmed rates shows an interval. Table 1 also lists the interrupt-placement runs as the later kernel with the classifier, while the first three controls in Table 8 deliver about 3.20, 3.42 and 3.48 Mpps, all above the 3.11 Mpps at which that configuration saturates (Table 2). Either Table 1 omits a kernel or something else changed.

**W4. The feature that justifies XPM is never compared (§6.1, §6.6).** After rates come out similar and cycles come out worse, supervised recovery is what remains. For the adapters it is argued from reading source; no adapter NF was killed. §6.1 adds that the protocol could be put into an adapter, and that XPM is worse for a native crash, which stops the manager and both chains. 84 of the roughly 103 ms to the first packet is process start-up, which has nothing to do with sharing. All kills are at 64 B and at moderate load.

**W5. The motivating case shows no benefit from sharing and the middle ground is unmeasured (§6.2, Table 6).** See section 3. The authors already have a knob for 0 to 400 ns of added work (Fig. 7) and a model that predicts where a copy stops mattering (Equations 1 and 2). They never sweep copying against transfer with it. That one figure would answer "when does sharing pay?".

**W6. Persistence of the slow state is inferred (§4, §6.3.1).** This is the paper's own addition to a known driver issue. The support is one size (192 B), p99 delay used where Little's law needs a mean, and whole-trial totals. The hysteresis claim needs a load step up and down within a run. I also could not find an XPM trial at 192 or 256 B that stayed fast above the copying rate; only xdpsock shows both outcomes at one load. Equation 3 rests on four cells at two sizes other than the calibration size and does not transfer: xdpsock reaches 4.15 and the dedicated adapter 2.48 Mpps at 128 B, where it gives 3.1, and their copy counters were not checked.

**W7. The other models add little (§6.3.3, App. B).** The interrupt model loses to a constant. The knee model at 250 ns simply returns its calibration value, so one held-out point (400 ns) is informative, and there 400 of 433 ns is imposed. As a modelling reader I would drop Appendix B or cut it to a paragraph.

**W8. The shared interrupt core is a design choice, not a law (§6.3.2, Table 8).** Moving one interrupt to its own core raises the classifier rate by 41 to 52% at 64 B. All mixed-chain comparisons use the shared layout, and redirect-only with split interrupts was not run. So the paper does not know the ceiling it discusses, or whether the ranking holds there.

**W9. Need is asserted (§1).** Who runs both kinds of NF on one host today, and why would they not wrap the native functions, given that they must be ported to XPM's in-process interface anyway (§2)?

## 7. Questions for the authors

1. With the earlier kernel booted today, what do the classifier and redirect programs deliver? Does the 35% survive?
2. What does redirect-only XPM deliver on the chains of Table 9?
3. Which kernel and program produced the first three rows of Table 8?
4. If you kill an NF under the adapter, how many buffers are lost and does the chain stop?
5. Does the slow state end when the load falls below 1.56 Mpps at 256 B, and does the system stay fast between 1.56 and 4 Mpps when it is brought there slowly?
6. What is the *mean* delay in the overloaded 192-byte trials, and what do the 256-byte trials show?
7. How do copying and transfer compare as NF work goes from 0 to 1 microsecond?
8. If native functions must be ported to your interface, how much more work is a port to the adapter?

## 8. Fixes most likely to raise the score

1. **C4, C1:** run a 2 by 2 of kernel build and XDP program on the mixed and one-kind chains, and rebuild Table 9 with matched programs. This addresses W1, W2 and the K3 risk.
2. **C4:** replace the five-of-five point with a loss curve and an interval, or report the saturated rate as the main metric. Use one search rule per comparison.
3. **C1, C5:** sweep NF work for copying, transfer and the fused adapter, with the model drawn on top. Use an encryptor with hardware AES in the motivating chain and run the adapters on it.
4. **C2, C3:** kill an NF under the adapter, and kill one under XPM in the backlog state.
5. **C5:** step the load up and down within a run and sample the send queue at 192 and 256 B.
6. **C6:** choose one message. I would lead with "a zero-copy path is not always zero-copy, and here is when sharing pays". Cut the abstract to four findings, move App. B, §6.5 and the KNI paragraph out, use one name for the confirmed rate, and define "classifier" at first use.
7. **C7:** give an anonymous artifact link.

## 9. JSON

See `outsider.json`, reproduced here:

```json
{
  "rubric_version": "1.0",
  "paper_commit": "31c2b17d",
  "reviewer": "non-specialist SIGMETRICS reader",
  "wrote_any_part_of_paper": false,
  "confidence": 3,
  "scores": {"C1": 2.5, "C2": 3, "C3": 3.5, "C4": 2.5, "C5": 3, "C6": 2.5, "C7": 3},
  "evidence": {
    "C1": "Section 1 argues need without evidence; the motivating scan-encrypt-monitor chain shows no capacity gain (Table 6) and the adapters were not run on it (6.2); recovery is exercised on that chain (6.6)",
    "C2": "Sections 1 and 8 credit CNDP with shared UMEM, fixed headers and home-pool return; the new part is permanent DPDK mbufs for ONVM processes plus recovery, which 6.1 says could be added to an adapter; the driver copy path and workaround were known [15]",
    "C3": "Explicit states and invariants (Fig. 3, 3.2), 20 hardware kills and 5,000 fixture attempts (6.6), stated fault model; all kills at 64 B and moderate load, none in the backlog state of 6.3.1",
    "C4": "Table 9 compares XPM's classifier with baselines on a redirect program and reverses an earlier result after an unexplained 19-23% fall (6.4); confirmed rates for one configuration vary by 22-46% (Tables 3, 4, 17); disclosed; one host and NIC family",
    "C5": "Copy path confirmed by one-byte and one-flag interventions (Table 7); registered interrupt model does not beat a constant (Appendix B); Equation 3 fitted afterwards with 4 informative cells; one informative held-out knee point (6.3.3)",
    "C6": "Two messages; undefined kernel terms (Section 2, 3.1); unexplained rate conflicts (6.4, Appendix I); Table 1 and the first three rows of Table 8 appear to disagree",
    "C7": "Artifact only planned, no location (Section 5); failed predictions, failed trials and unfavourable sessions are reported (Table 13, Appendices I and J)"
  },
  "caps": [],
  "desk_failures": ["D5: the PDF gives no location for the planned artifact"]
}
```
