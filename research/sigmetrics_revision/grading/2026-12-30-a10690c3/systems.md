# Review: XPM: Zero-Copy Interoperability for Heterogeneous Network Function Chains

Reviewer role: systems and networking (NFV, DPDK, AF_XDP, eBPF/XDP, NIC drivers). Paper commit a10690c3. Rubric 1.0. I wrote no part of this paper. Confidence 4 of 5.
Read: the whole PDF with appendices, and the supplied data files. I opened no earlier review, score or history.

## 1. Summary

XPM is a user-space manager that registers one UMEM with the AF_XDP sockets of two ports and gives each frame a permanent DPDK mbuf, so that rebuilt OpenNetVM (ONVM) processes and in-process "native" functions can hand frames to each other without copying payload. The paper measures what limits such a chain: a copy path in the mlx5 driver for frames up to 256 B, the interrupt core, and the copy at the crossing when copying is used instead of ownership transfer. Against adapters that run the native functions inside ONVM, XPM has similar loss-limited rates and 7-9% more overloaded throughput, for up to about twice the cycles, and it restarts a killed ONVM NF with a shorter gap.

## 2. Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem | 2.5 | §1 motivates with an ONVM scanner and encryptor feeding an AF_XDP flow monitor. In that chain at 1518 B "neither the handoff nor the design matters" (§6.2, all 20.9 kpps); at 64 B the lead is 9%. Need is argued ("operators may want"), not shown. Existing AF_XDP programs must be ported in both designs (§1). A different real chain (scanner, router, monitors) does show a benefit, so not 2. |
| C2 Novelty | 3.0 | Known parts: mempool as UMEM (DPDK AF_XDP PMD), home-pool return and shared UMEM (CNDP), RCU-style grace period. New combination: permanent pinned mbufs serving two runtimes, with a frame audit (§3). The driver copy path and its workaround were known [15, 23]; that the state persists until a pool drains (§6.3.1, Fig. 6) is new. |
| C3 Design and correctness | 3.5 | Precise state machine, invariants, boundary guard and CAS-checked builds (§3.2-3.4). 30 hardware kills with balanced audits. But all kills are at 1.0 Mpps or less and 64 B, about a quarter of capacity; the 5,000-attempt fixture uses a model of the manager; and a worker stall that stops the copying chain is unexplained (App. H). |
| C4 Evaluation | 2.5 | Strong points: interleaving, layout search for all systems, two metrics. Problems: Table 3 says it covers every session but omits one in which XPM loses at 64 B; the recovery comparison is unmatched in polling interval; no mixed chain over the mlx5 PMD (disclosed); one host and one NIC; rankings change with the kernel build for unknown reasons (§6.4). |
| C5 Modelling | 3.5 | Causal finding confirmed by intervention (flag off, 256 against 257 B, Table 5), also seen in xdpsock and the fused adapter. Knee model works for imposed work (§6.2, App. M). Against: the "new size" test repeats calibrated descriptor layouts, the drain-time prediction misses by 1.5-3.5 times, and the IRQ model does not beat a constant (App. B). |
| C6 Presentation | 2.5 | An expert can follow it. The abstract holds more than twenty numbers. Table 13 runs off the page and loses about a third of its length. The abstract's 89 ms appears nowhere in the body. The reader must track three kernel builds, two XDP programs, two layouts, two metrics and about ten sessions. |
| C7 Reproducibility | 3.5 | I regenerated nearly every headline from the data. Many failed predictions are reported. But the artifact is "planned", the seven-size test behind an abstract claim is not in the data I was given, one contrary session is not listed, and part of the registry table cannot be read. |

Weighted total 2.9. Cap K3 applies, so the total is 2.5.

## 3. Caps

**K3 holds.** Two headline claims mislead without a condition that the abstract omits. Either one is enough.

1. *Recovery, 89 ms against 2.2 s.* The difference is mostly a polling constant that was changed in XPM and not in the baseline. The paper's own registration (matched-crash-predictions.json) says, before the trials, that the stock manager polls once a second, the stock library sleeps one second while waiting for an ID, and XPM polls about every 10 ms with a 1 ms library. The body says it in half a sentence (§6.1 "mostly from one-second polls in ONVM", §6.6). In addition, benchmark-update-values.csv holds c1-gap-min/med/max = 2.029/2.073/2.089 beside c1-reclaim-med = 1.81. I read this as XPM's own gap, in seconds, before it got "millisecond NF startup polling" (App. A). If that is right, XPM with ONVM's sleep needed 2.07 s, about the same as the adapter, and the paper does not say so. The authors should confirm or correct this reading. The cap does not depend on it.
2. *"Predicts its rate within 1.0% at six new sizes".* By the driver rule in Appendix L, a copied frame takes ceil(S/16) segments, and both the packing and the predicted rate depend on S only through that number. All six sizes share it with a size already used to fix the model: 120 with 128, 168 with 176, 200 with 208, 216 with 224, 236 with 232 and 240, 248 with 256. For the six sizes the "prediction" is therefore the rate already measured at a neighbour 4 to 8 bytes away. The only registered size with a new segment count relative to usable calibration data, 136 B, gave no usable trial. The abstract mentions neither fact, and the body discloses only the second.

K1 no. K2 no: I found no abstract claim that is false, and the omitted session (weakness 2) contradicts §6.1 and Table 3, not the abstract. K4 no: §6.4 says that no mixed chain over the mlx5 PMD was built and that it could win. K5 no.

## 4. Abstract, sentence by sentence

| Claim | Verdict | Evidence |
|---|---|---|
| ONVM NFs "rebuilt from unmodified source" share buffers with native NFs on a stock kernel | Accurate | §3.2, §3.6. Needs the modified ONVM library. Shown for ONVM example NFs. |
| The mlx5 driver copies small frames when transmissions back up | Accurate, known | §6.3.1, [1, 15, 23] |
| Costs 25-61% of the saturated rate at 128 to 256 B | Accurate | I get 4.004 to 2.961 and 3.982 to 1.560 Mpps from egress-inline-trials.csv alone: 26% and 61% |
| At 192 and 256 B the state outlasts the overload until a pool has drained | Accurate | Fig. 6. Only when load falls below the slow rate; above it, none of 9 trials recovers. |
| Model fixed in advance, within 1.0% at six new sizes | **Misleading** | See K3, item 2. Also omits the seventh registered size and two earlier registered versions that failed. |
| Avoiding a copy pays only while the copy is the slowest stage, up to about 460 ns | Accurate at the loss limit | 1/2.021 Mpps - 33 ns = 462 ns. Overloaded, transfer still leads by 10% at 600 ns and 6% at 800 ns. Depends on one thread using plain memcpy in the shared layout. |
| Transfer doubles copying when NFs only forward | Accurate at 1518 B only | 4.042/2.021. It is +65% at 1024 B, +17% at 512 B, 0 at 128 B, -5% at 256 B (Table 2). The size is in the previous sentence and easy to miss. |
| Adds two thirds with a scan of the payload start, nothing with a full scan | Accurate | 3.026/1.814 = 1.67; 1.488 against 1.516 |
| Overloaded, 7-9% more than adapters in best layouts | Accurate but under-conditioned | I get 6.7-9.0%. Forwarding NFs only, at 64, 512, 1024 and 1518 B. With real scanners in the same layouts it is about 1-10% (Table 17). At 256 B in the shared layout XPM is 0.9% behind. |
| Within 0.1% loss, 5% less to 8% more at 512 to 1518 B | Accurate | 3.980/4.188, 4.189/4.306, 4.655/4.422, 4.655/4.306 |
| Up to twice the CPU cycles and every core | Accurate | 21.4 against 11.4 kcycles (1.88) |
| Leads ONVM over AF_XDP by 6-15% and FLASH by 7-25% | Accurate for the loss-limited rate, metric not stated | Rates are searched in 6% steps. By saturated rate, which §5 prefers for capacity, the ONVM lead is 5-8%. |
| With an inspecting program the orders change with the build; bypass was about twice as fast | Accurate | 6.891/3.234 = 2.13, 5.512/2.911 = 1.89 |
| XPM recovers every buffer and resumes after a median of 89 ms | Number correct, not traceable | Median of the five SIGKILL trials of 29 December (84.1 to 90.2 ms). The body gives 85 ms (10 trials), 95 and 92.6 ms (24 December). |
| Stock adapter never resumes, and needs 2.2 s with a watchdog | **Misleading** | See K3, item 1. Also true only for SIGKILL: after SIGTERM the stock adapter resumes without a watchdog (§6.1). |

No abstract sentence is false.

## 5. Numbers recomputed

All from the supplied CSV and JSON files with small read-only scripts.

1. Best-layout overloaded lead: 7.7, 8.5, 8.1% at 64 B; 9.0% at 512; 8.7% at 1024; 7.0, 7.4, 6.7% at 1518. Matches.
2. Transfer against copying in Table 2: 2.00, 1.65, 1.17 at 1518, 1024, 512 B. Matches.
3. ONVM and FLASH leads in Table 6: 6.2-14.8% and 6.9-25.0%; saturated ONVM lead 4.6-7.6%. Matches. Cycles show equal core use within each comparison (2.2 core-equivalents for FLASH and one-NF XPM), which the paper should state.
4. Table 3: every printed cell matches. **One session is missing** (weakness 2).
5. Crash: XPM median 84.6 ms over ten trials and 89.2 over the five SIGKILL trials; adapters 2.16-2.18 s; stock adapter 0 of 5 after SIGKILL. Matches.
6. Cycles at a common load: 1.88 (25 December, 1518 B). Matches. "At each system's own confirmed rate 1.4-1.7" fits 25 December only. In the best layouts the same ratio is 1.89 at 512 B, 1.84 at 1024 B, 1.66 at 1518 B and 1.25 at 64 B, and 1.79 at 256 B in Table 2's session. The text does not say which session it uses.
7. Bypass reference: 2.13 and 1.89. Matches.
8. Not possible: the trials at 120, 136, 168, 200, 216, 236 and 248 B are in none of the files I was given. december29-descriptor-sizes.csv holds only the earlier sizes.

## 6. Strengths

- The driver finding is careful. A one-byte change and a driver flag isolate the cause, and the backlog of one buffer pool is shown by two independent routes (latency and drain counts). Anyone who benchmarks AF_XDP on mlx5 should know this.
- The authors search core layouts for the baselines as well, and report that their own first layout lost to both adapters.
- They report many results against themselves: failed predictions, bypass twice as fast, cycles, TCP starvation, and a kernel build on which XPM trails.
- The ownership protocol is specified well enough to reimplement, with a stated NF contract and fault model.
- The data allow a reader to check nearly every headline.

## 7. Weaknesses, most important first

1. **The recovery advantage is mostly a constant** (abstract, §6.1, §6.6, Table 9). See K3, item 1. The fair baseline is the adapter with the watchdog and the same 1 ms and 10 ms polls. After §6.1 shows that a 142-line watchdog restores recovery, the gap length is what remains of this argument, and it is not an architectural result. This matters because the paper names recovery as a main reason to choose XPM (§1, §9).

2. **Table 3 omits a session that contradicts it.** The text says "Table 3 covers every session with this placement" and that XPM leads "in 5 of 6" at the sizes other than 1518 B. The local-irq experiment of 29 December (december28-trials.csv, systems xpm-remote, dedicated-remote, fused-remote) runs the same chain with the interrupts on the remote CPU 23, on build 163. At 64 B XPM confirms 3.561 Mpps and the dedicated adapter 3.724, so XPM is 4.4% behind: two of five XPM trials at 3.957 Mpps lost 0.19 and 0.15%. At 1518 B XPM leads by 6.1%. One day earlier Table 2 gives XPM 4.042 at 64 B. §5 promises to name sessions that disagree. This one is not named.

3. **The held-out test of the driver model tests almost nothing new** (§6.3.1, App. L, Fig. 7 right). See K3, item 2. The registered bound was 5%, and the new sizes differ from calibrated ones by at most 6.7% in length, so a rate proportional to bytes would pass that bound at five of the six sizes. The measured errors of at most 1.0% do show that the rate follows segments and not bytes, which is useful but much less than the abstract suggests. The value of the two times per descriptor, and why there are two, remains unexplained.

4. **The motivating scenario and the evaluated one differ.** The scanner, encryptor and monitor chain gains nothing at 1518 B. The paper justifies AF_XDP by hosts that rely on XDP programs (§2), but the headline comparisons use a program that ignores packet contents and takes the whole queue. That is the case in which the mlx5 PMD, which also coexists with the Linux driver, would serve. The inspecting classifier has no loss-limited mixed-chain result on build 163 and none in the best layouts. An overloaded XPM leaves Linux TCP 0.18 Mbps on the shared queue and 42 on a separate one, and an idle one already costs TCP 20-37% (§6.5), which weakens the case for sharing the host.

5. **It is unclear when an operator should choose XPM.** The fused adapter gives the same function at similar loss-limited rates with about five busy cores against nine. "Native" functions must be ported to XPM's own callback interface, not run as existing AF_XDP programs. A native crash stops both chains in XPM and only one process in an adapter. Against a full budget of nine cores, the adapter's idle cores could serve a second queue. The strongest mixed baseline, an adapter over the mlx5 PMD, is acknowledged but not built.

6. **Results depend on the kernel build and nobody knows why** (§6.4, App. O). One-NF classifier saturation moves from 3.3-3.4 to 4.8-4.9 Mpps between two builds with the same binary, more than any lead claimed over ONVM or FLASH. Each build is one or a few boots.

7. **The copying baseline is weak.** One thread, plain memcpy, no prefetch, and no layout search of its own. In the best layout it stops almost completely (under 0.01 Mpps) for unknown reasons (App. H, Table 17). The counters point to a stalled manager worker. The same worker also runs in transfer mode, which did not stop in the tests, so this needs an explanation.

8. **Table 13 is cut off.** It claims to list "every expectation registered from 28 to 30 December". The table continues below the physical page. No outcome of the core-layout and best-layout registrations is visible, so they are missing or in the part that is cut off. By my calculation one of them failed (local-irq I3: XPM 3% behind the better adapter at 1518 B), and its registration says the paper must then attribute XPM's lead to placement.

9. **Related work.** X-IO (NetSoft 2023) offers a unified zero-copy shared-memory I/O interface for chained functions and is not discussed. DPU and RDMA shared-memory data planes such as Palladium/NADINO address buffer ownership across engines and deserve a sentence.

## 8. Desk checks

| Check | Result |
|---|---|
| D1 | Pass. Technical content ends on page 20. Table 13 in the appendix overflows its page and must be fixed. |
| D2 | Pass. I found no names or identifying links. |
| D3 | Pass (§5). |
| D4 | Pass for those I checked: [5], [7], [15], [18], [23], [40] exist and fit their sentences. I did not check all 41. |
| D5 | **Fail as written.** The artifact is "planned" and the PDF does not say where it will be released. |
| D6, D7 | Cannot be judged from the PDF. |

## 9. Questions for the authors

1. What is c1-gap-med = 2.073 in benchmark-update-values.csv? What is the adapter's gap with the watchdog and XPM's polling intervals?
2. Why is the shared-layout arm of the 29 December local-irq session absent from Table 3 and from the "5 of 6" count?
3. For which of the six new sizes does the model predict a rate that differs from one already measured? Can you test 136 or 144 B at a higher offered load, or 100 B, where the segment count is new?
4. Why does the exporting worker stall in the best layout with copying, and can transfer mode stall in the same way with more NFs or a slower NUMA path?
5. What are the loss-limited rates with the classifier in the best layouts on build 163?
6. How does a fused adapter with two queues use the cores that XPM needs?

## 10. Fixes most likely to raise the score

1. Run the crash comparison with matched polling in both systems and state the result in the abstract. If the gaps are similar, claim the built-in audit and buffer recovery, not speed. This removes one ground for K3.
2. Say in the abstract and §6.3.1 that the six sizes share descriptor layouts with calibrated sizes, or run a size with a new layout. This removes the other ground.
3. Add the 29 December session to Table 3, correct "5 of 6", and discuss why 64 B does not repeat.
4. Measure the classifier in the best layouts and lead with the XDP-program scenario that motivates the design. Add the adapter over the mlx5 PMD.
5. Split Table 13 across pages, make the 89 ms traceable in the body, and label the session behind "1.4-1.7".
6. Cut the abstract to one message and about six numbers.

```json
{
  "rubric_version": "1.0",
  "paper_commit": "a10690c3",
  "reviewer": "systems and networking",
  "wrote_any_part_of_paper": false,
  "confidence": 4,
  "scores": {"C1": 2.5, "C2": 3, "C3": 3.5, "C4": 2.5, "C5": 3.5, "C6": 2.5, "C7": 3.5}
}
```
The full JSON, with evidence and caps, is in systems.json.
