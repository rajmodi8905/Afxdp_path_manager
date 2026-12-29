# Review: XPM: Zero-Copy Interoperability for Heterogeneous Network Function Chains

- Reviewer role: systems and networking (NFV, DPDK, AF_XDP, NIC drivers)
- Rubric version 1.0, paper commit 62d71a30
- I wrote no part of this paper. I read no earlier review or score.
- Confidence: 4 of 5

## Summary

XPM registers one UMEM for two AF_XDP ports and gives every frame a permanent pinned mbuf, so that rebuilt OpenNetVM (ONVM) NFs and in-process callbacks can pass frames without a copy, with recovery when an ONVM process dies. The evaluation studies what limits such a chain: a known copy path in the mlx5 driver that persists under load, the NF cost at which avoiding a copy stops paying, and the cost against adapters, FLASH, and ONVM. The measurement work is careful and unusually candid, but the advantage over a simple adapter is small, is measured in a layout that handicaps the adapter, and rests in the abstract on a failure comparison that is not like for like.

## Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem and significance | 2.5 | The need is stated as "operators may want" (abstract, §1), without deployment evidence. In the scan, encrypt, and monitor chain that motivates the paper, transfer equals copying at 1518 B (Table 15), and XPM equals both adapters (20.9 kpps, §6.2). Gains over the adapters appear at 64 B (0.648 against 0.592 Mpps) and for a scanner that reads 64 bytes (3.026 against 2.698). |
| C2 Novelty | 2.5 | §8 itself credits CNDP with shared UMEM, fixed per-frame headers, and home-pool return, and the DPDK AF_XDP PMD with zero copy between mempool and UMEM. The adapters already form a zero-copy mixed chain. New are the two representations of one frame, owner-tag recovery across runtimes (§3.4), and the finding that the known mlx5 copy state persists (§6.3.1). |
| C3 Design and correctness | 3.5 | Explicit states and two invariants (§3.2), compare-and-swap checks in validation builds, and a shutdown audit (§3.4). All 20 hardware recoveries balance. Tests run only at 0.5–1.0 Mpps and 64 B, there is no proof, and a native crash stops the manager. |
| C4 Evaluation soundness | 2.5 | See weaknesses 1 to 4. Repeated sessions, interleaving, and disclosure keep this above 2. |
| C5 Modelling and insight | 3.5 | The flag and one-byte interventions confirm the cause of the small-frame loss, and the backlog equals one pool within 2% in 11 of 12 trials (§6.3.1). The NF model predicts the knee (Figure 5, Appendix L). Equation 3, the single descriptor time, and the interrupt model fail their registered tests (Tables 10 and 13). |
| C6 Presentation | 2.5 | About 20 numbers in the abstract, from two kernels and two XDP programs. A reader needs Table 1 to decode each result. The abstract and §6.4 disagree on one headline number. |
| C7 Reproducibility and integrity | 3.5 | Every headline number that I recomputed matches the data. Table 13 lists 12 failed expectations out of 24. The artifact is "planned", the victims of the crash trials are not broken down, and the estimator behind Appendix K is not described. |

Weighted total 2.8. With cap K3: **2.5, weak reject**.

## Caps

**K3 applies**, for the last two sentences of the abstract: when an ONVM NF is terminated, XPM resumes in all 20 trials and the adapters in none of 27. The two counts describe different faults. The abstract does not say so. §6.1 says that the adapter processes were "killed", but not which processes they were.

| | XPM, 20 trials | Adapters, 27 trials |
|---|---|---|
| Signal | 10 SIGTERM, 10 SIGKILL (§6.6) | SIGKILL (setup in `adapter-crash-predictions.json`) |
| Process killed | ONVM NF | 9 ONVM NF only, 9 native function only, 9 both |
| Restart | by XPM's supervisor | by the test harness. Refused in 18: "ID already in use" (9), "core is busy" (9) |

- Stock ONVM handles SIGTERM. Its library catches the signal and announces the stop, and the manager then drains the rings, clears the service map, and frees the ID and core. I checked the public source. Half of XPM's trials therefore use a fault for which the adapters may also recover. That case was not tested.
- 18 of the 27 kills hit a process that hosts native functions. §6.1 says that the equivalent crash in XPM stops the manager, and with it both chains. For those faults the design comparison favours the adapter.
- The strictly comparable evidence is 3 trials: an ONVM-only process killed, and a replacement admitted.

The narrower claim is true: a stock ONVM manager does not recover from SIGKILL, and all 9 admitted replacements received nothing. The abstract should say that.

I considered K2 and K4. K2 does not hold, because no headline claim is false as a whole. K4 does not hold, because §6.4 says that no mixed chain was built over the mlx5 PMD and that it could win.

## Abstract, sentence by sentence

| Claim | Verdict | Evidence |
|---|---|---|
| Compatible ONVM NFs, rebuilt from unmodified source, share buffers with in-process native NFs on a stock kernel | Accurate | §3.1, §3.6. It says "compatible" and "in-process". |
| mlx5 copies frames of 128 to 256 B, which costs 25–61% of the saturated rate | **Misleading** | True for the redirect program at 128, 192, and 256 B on build 149. With the classifier, §6.3.1 reports no loss at 128 B. On build 163 the authors' own data give 6% at 144 B (3.98 against 4.25 Mpps) and 18% at 128 B (3.50). The paper reports 144 B only as "no usable trial". |
| At 192 and 256 B the state lasts until a buffer pool has drained | Accurate | 11 of 12 trials end at 32,329–32,759 packets. It holds only for loads below the slow rate. |
| Avoiding a copy pays up to about 600 ns of NF work at 1518 B | Accurate | Table 2, equal PDR at 600 ns. In overload transfer still leads by 10%. |
| Transfer doubles the rate of copying when NFs only forward | Accurate at 1518 B only | Table 2: +65% at 1024 B, +17% at 512 B, +5.6% at 64 B, 0 at 128 B, −5.5% at 256 B. The size is in the previous sentence and should be in this one. |
| Transfer adds two thirds for a header scan | Accurate | 3.026 against 1.814 Mpps |
| Transfer adds nothing for a full scan | **Misleading**, against XPM | True for the PDR only (1.488 against 1.516). Transfer's rate follows a 10% back-off that the text does not mention, and it passed surveys at 2.25 Mpps offered, where copying loses 12%. Saturated, transfer leads by 12% (1.664 against 1.479) and by 25% in the scan-depth run. At the confirmed rates the median p99 is 0.14 ms against 3.8 ms, which the paper does not report. |
| XPM sustains 8–9% more than the adapters, for up to twice the cycles | Accurate as worded, but fragile | See weaknesses 1 and 3. |
| On chains of one kind XPM leads FLASH and ONVM over AF_XDP by 6–25% | **Misleading** | FLASH was measured with one NF, which XPM runs inline in its RX thread. That is not a chain. The leads need the redirect program. The +6.2% cell against ONVM breaks the paper's own ranking rule (weakness 3). |
| With a program that inspects packets, these orders change with the kernel | Accurate | Tables 6 and 18 |
| ONVM on the NIC's DPDK driver is 1.7–2.1× as fast | **Misleading**, partly against XPM | §6.4 gives 2.1× and 1.9×. I can obtain 1.7 only across sessions. The comparison uses one ONVM NF, the classifier, and build 149, where the classifier is slow. Against the redirect rates of Table 6 the ratios are 1.7 at 64 B and 1.2 at 1024 B. No mixed chain was compared. |
| XPM resumes in all 20 trials, the adapters in none of 27 | **Misleading** (K3) | See Caps. The medians of 52 and 95 ms are correct. |

I call no sentence false.

## Recomputed numbers

All from `data/`, medians over the confirmed or saturated trials.

| Number | Paper | Recomputed |
|---|---|---|
| PDR at 1518 B: XPM, adapters, copying | 4.042, 3.724, 2.021 | 4.042, 3.724, 2.021 |
| FLASH and XPM, one NF, 64 and 1024 B | 4.286, 4.287 and 4.820, 5.359 | same |
| ONVM and XPM, four NFs, 64 B | 3.965 and 4.553 (+14.8%) | same |
| Saturated rate at 256 B, copying on and off | −61% | 1.557 and 3.982, −60.9% |
| Median gap, ONVM-only and mixed | 52 and 95 ms | 52.3 and 94.8 ms |
| Cycles at a common load, XPM and fused adapter | 28.0–28.3 and 14.9–15.2 G/s | 28.0–28.3 and 14.9–15.2 |
| Error of the interrupt model and the constant, first set | 10.8% and 9.0% | 10.75% and 9.04% |
| ONVM over mlx5 against XPM | 1.7–2.1× | 2.13 and 1.89 in the same session |

## Strengths

1. The driver finding is useful beyond XPM. The interventions are clean, xdpsock and the fused adapter show the same state, and the backlog of one pool explains the latency.
2. The paper reports results against itself: 12 failed expectations, a session in which XPM trails, kernel builds that reverse an order, and faster kernel bypass.
3. The crossover experiment gives a practical rule for when zero copy matters, and tests it with real NFs.
4. The ownership protocol is described precisely, including the awkward cases: private bursts, deferred drops, and ring retirement.
5. Comparisons are interleaved, socket modes are verified, and rates come with stated search rules.

## Weaknesses, in order of importance

**1. The adapter comparison uses a layout that suits XPM (§5, §6.1, §6.3.2, §6.4, Table 2).** All mixed chains share one interrupt core on a NUMA node that is not the NIC's, because XPM needs the eight local cores for polling. By cycles, and at 3.3 GHz, XPM keeps about 9 cores busy, the dedicated adapter 7, and the fused adapter 5. The fused adapter would fit on the NIC's node together with its interrupt core, and would have cores left for a separate transmit interrupt. The paper gives the size of both effects. The dedicated adapter saturates 15% below the same PMD in a one-port chain with a local interrupt core (§6.4), and a separate transmit interrupt adds at least 41% at 64 B for the classifier chain (§6.3.2). Either could exceed the 6–9% lead of XPM. §6.3.2 concedes that the results "do not show the best placement" but does not say that the adapter alone has the spare cores. The claim that the second runtime "costs CPU time more than speed" is therefore untested.

**2. The failure comparison is not like for like (abstract, §6.1, §6.6).** See K3. Recovery is the main reason to choose XPM over an adapter, so this matters more than its length in the paper suggests. §6.1 also admits that the same protocol could be added to an adapter. That variant is the baseline that would show whether the second runtime is needed.

**3. Small leads rest on the search grid (Tables 2 and 6, Appendix Q).** The 8–9% at four sizes is one ratio of two grid points. Both adapters stop at 0.98 × 3.80 and XPM at 0.98 × 4.125 in every row, because the two were surveyed on different grids. §5 says that the saturated rate is the measure of capacity. By that measure the lead is 5.8–6.5% (4.206, 4.235, and 4.259 against 3.948, 3.999, and 4.027). In Table 6, for one ONVM NF at 64 B, XPM confirms 4.10 Mpps, but ONVM has passing trials at 4.29 and 4.375. This breaks the rule in §5, since the order also does not repeat across sessions. The +6.2% there is a ratio of two 10% back-offs, and the saturated lead is 4.6%.

**4. The one-kind results are unstable and thin (§6.4, Tables 6 and 18).** The order against ONVM and FLASH reverses between two builds of the same kernel version, with the same binary. The cause is unknown, and each build is one or a few boots. The abstract still leads with the favourable build, from one session. FLASH is run only as a single forwarder. Its contribution is zero-copy linking of several NFs, which needs its own kernel. The paper does not say so and does not explain why no FLASH chain was run. Appendix M shows XPM losing about 10% from one to four NFs, most of it at the second, so the one-NF lead cannot be extended to chains.

**5. The benefit is weak in the motivating scenario (§1, §6.2, Appendix G).** The introduction motivates an ONVM scanner and encryptor that feed a native monitor. At 1518 B neither the handoff nor the design matters there. Existing AF_XDP applications must be ported in both designs, to an mbuf or to a callback. What remains for XPM is an interface preference, supervised recovery that an adapter could also have, and a worse outcome when a native function crashes.

**6. The driver claim is wider than its evidence (§6.3.1, Appendix K, Table 13).** The range of 25–61% comes from three sizes and one program. The descriptor results use a rate "while copying" that a script derives by subtracting the estimated in-place part of each trial. The text says "the chain delivers". For 176, 232, and 240 B the delivered rates are 29–34% above the rule, not 24–27%. The paper should define the estimator and print the delivered rates, including those at 144 B.

**7. The paper does not measure the strongest alternative (§6.4).** A mixed chain over the mlx5 PMD "could outperform every mixed chain we measured". The paper is honest about this, but the need for AF_XDP then depends on XDP programs, and no experiment uses one that does useful work beside a mixed chain below its limit. In §6.5 a loaded XPM leaves TCP 0.18–42 Mbps.

**8. The paper is hard to read.** Three kernels, two XDP programs, two rate definitions, and several search rules interact. The main text often gives a result, its exception, and the exception to that. Several decisive facts are only in appendices, which reviewers need not read.

## Desk checks

| Check | Result |
|---|---|
| D1 | Pass. Technical content ends on page 20. The appendices hold evidence that the main text depends on. |
| D2 | Pass for the PDF. Before release, check the data for host names. The crash logs contain a tag that looks like one. |
| D3 | Pass. AI use is disclosed in §5. |
| D4 | No problem found. I confirmed [7], [23], [5], [15], [1], and [18] online, and did not check every reference. |
| D5 | **Fail for now.** §5 describes a planned artifact but not where it will be hosted. |
| D6, D7 | Cannot be checked from the PDF. |

## Questions for the authors

1. What does the fused adapter deliver with its interrupt core on the NIC's node, and with separate cores for the two interrupts, within the nine cores that XPM uses?
2. Which processes did the 27 kills hit, and what happens to an adapter after SIGTERM and a restart?
3. Where does the 1.7 in "1.7–2.1×" come from, and why does §6.4 give 1.9 and 2.1?
4. Why is there no FLASH chain with two or more NFs?
5. How much work is it to add owner tags and a supervisor to the ONVM manager under the adapter? What would XPM still offer then?
6. What is different between builds 149 and 163? Do the results on each repeat after a reboot?
7. At a full scan, transfer passed one of five trials at 2.205 Mpps offered and both 5 s surveys at 2.25. Is "nothing" a result of the 10% back-off?

## Fixes most likely to raise the score

1. **Rewrite the failure sentence (removes K3).** For example: "After SIGKILL, XPM resumed in all 10 trials. Adapters on the stock ONVM manager resumed in none of 9, even with an admitted replacement." State in §6.1 what each kill hit. Better, run the same signals and the same victim on both sides.
2. **Give the adapters their best layout within the same core budget (C4).** Report the result whichever way it goes.
3. **Add the supervisor to an adapter, or argue with measurements why that is not enough (C1, C2, C4).**
4. **Repeat Table 6 in a second session after a reboot, and add a FLASH chain (C4).** Otherwise say "one native NF" in the abstract.
5. **Use one rate for ranking.** Report saturated leads beside PDR leads in Tables 2 and 6, and survey both systems on the same grid (C4).
6. **Correct the 1.7–2.1× and 25–61% claims,** with program, sizes, and kernel (C6).
7. **Build the paper around the driver state and the crossover rule,** which are its strongest general results, and cut the abstract to about six numbers (C2, C6).

```json
{
  "rubric_version": "1.0",
  "paper_commit": "62d71a30",
  "reviewer": "systems and networking",
  "wrote_any_part_of_paper": false,
  "confidence": 4,
  "scores": {"C1": 2.5, "C2": 2.5, "C3": 3.5, "C4": 2.5, "C5": 3.5, "C6": 2.5, "C7": 3.5},
  "evidence": {
    "C1": "Need is stated as 'operators may want' (abstract, section 1) with no deployment evidence. In the motivating scan-encrypt-monitor chain at 1518 B, transfer equals copying (Table 15) and XPM equals both adapters (20.9 kpps, section 6.2). A gain over the adapters appears at 64 B (0.648 vs 0.592 Mpps) and with a header-only scan (3.026 vs 2.698).",
    "C2": "Section 8 credits CNDP with shared UMEM, fixed per-frame headers and home-pool return, and the DPDK AF_XDP PMD with zero-copy mbufs over UMEM. The adapters of section 6.1 already form a zero-copy mixed chain. New: pinned mbuf plus holder on one frame, cross-runtime owner-tag recovery (section 3.4), and the persistence of the known mlx5 copy state (section 6.3.1).",
    "C3": "Sections 3.2-3.4: explicit states, two invariants, compare-and-swap checks, shutdown audit. 20 of 20 hardware recoveries balance (revision-recovery.csv) and 5,000 fixture attempts pass (section 6.6), but at 0.5-1.0 Mpps and 64 B only, without a proof, and a native NF crash stops the manager.",
    "C4": "Table 2 (8-9%) is measured in a layout with a remote-NUMA interrupt core that costs an adapter about 15% (section 6.4), while the fused adapter uses about 5 of 9 cores. The crash comparison (section 6.1 against 6.6) uses different faults. The order of Table 6 reverses in Table 18. FLASH is tested with one NF only.",
    "C5": "Section 6.3.1: flag and one-byte interventions confirm the copy path, and the backlog equals one pool within 2% in 11 of 12 trials. Figure 5 and Appendix L predict the NF knee. Equation 3, the single descriptor time and the interrupt model fail their registered tests (Tables 10 and 13).",
    "C6": "The abstract holds about 20 numbers from two kernels and two XDP programs. Table 1 is needed to decode each result. Section 6.4 gives 2.1x and 1.9x where the abstract gives 1.7-2.1x. Decisive evidence sits in Appendices K, N, P and R.",
    "C7": "All headline numbers that I recomputed match the data files. Table 13 lists 12 failed expectations out of 24. The artifact is only 'planned' and has no location (section 5), the victims of the 27 crash trials are not broken down, and the estimator behind Appendix K is not described."
  },
  "caps": [
    {"id": "K3", "evidence": "Abstract: 'When an OpenNetVM NF is terminated, XPM recovers every buffer and resumes delivery in all 20 trials ... The adapters resumed in none of 27.' The abstract omits that the faults differ. 10 of the 20 XPM trials use SIGTERM, which stock OpenNetVM handles with a clean stop, and all 27 adapter trials use SIGKILL. 18 of the 27 kills hit a process that hosts native functions, a fault that would stop XPM's manager. In 18 of 27 the replacement was refused because the harness reused the instance ID or the core. Only 3 of the 27 kill a process that hosts only an ONVM NF and admit a replacement (adapter-crash JSON files, fields hosts and replacement_exited_during_trial)."}
  ],
  "desk_failures": ["D5: section 5 describes a 'planned artifact package' but does not say where it will be hosted"]
}
```
