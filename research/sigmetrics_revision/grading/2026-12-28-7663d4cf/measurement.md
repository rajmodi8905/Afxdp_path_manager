# Review: XPM: Zero-Copy Interoperability for Heterogeneous Network Function Chains

- Reviewer role: measurement and modelling
- Paper version: 7663d4cf
- Involvement: I wrote no part of this paper and read no earlier review.
- Confidence: 4 of 5
- Material used: `paper.pdf` with all appendices, the files in `data/`, the 2027 call for papers, and web searches to confirm four references.

## Summary

XPM shares one AF_XDP packet region between OpenNetVM processes and in-process native functions, passes frame ownership instead of copying, and recovers the frames of a killed OpenNetVM NF.
The study finds that one kernel interrupt core and a copy path in the mlx5 driver limit such a chain, that a fused adapter reaches similar rates with about half the cycles, and that ownership transfer helps only when NFs just forward packets.
The driver-copy intervention is good work and the paper is unusually open about results against itself, but the model is a fit made after the data, the comparisons with FLASH and OpenNetVM are unmatched and changed sign between campaigns, and the paper's own motivating chain gains no capacity.

## Scores

| Criterion | Score | Evidence |
|---|---|---|
| C1 Problem | 2.5 | §1 argues the need and does not show it. The scan, encrypt and monitor chain "matches our motivating example" (§6.2) and gains nothing from transfer (Table 6). Recovery is shown on that chain (§6.6), which keeps this above 2. |
| C2 Novelty | 3.0 | A new combination: pinned mbufs over a shared UMEM, plus an audit and recovery that span both runtimes (§3.2, §3.4, §8). CNDP already shares a UMEM and returns frames to home pools. The driver copy and its workaround were public [15, 23]; the persistence result at 192 and 256 B is new. |
| C3 Design | 3.5 | Precise ownership states, conservation and home-return invariants, and a grace period (§3.2 to §3.4). 20 of 20 hardware trials balance, and 5,000 local attempts record no failure (§6.6). Only fail-stop of an OpenNetVM NF at moderate load is tested. A native NF crash stops the manager. |
| C4 Evaluation | 2.5 | Table 9 compares XPM's classifier with baselines on a redirect program, and both orders were the opposite in earlier campaigns (§6.4). Most of this is disclosed, and the adapter and copying comparisons are repeated, which keeps this above 2. |
| C5 Modelling | 3.0 | A causal explanation of the 192 to 256 B loss, confirmed by a registered intervention (Table 7). The model works in a limited range. The predictions registered in advance lose to a constant (Table 13). |
| C6 Presentation | 3.0 | Exact prose and honest qualifiers, but 17 tables, two kernels, two XDP programs and at least six sessions. A reader outside the area cannot tell which number to keep. |
| C7 Reproducibility | 3.5 | The supplied trial data reproduce the 25 to 27 December tables. Failed predictions and failed groups are reported. Older campaigns exist only as summary values, and the artifact is "planned" (§5). |

Weighted total: 2.875, reported as 2.9 (weak reject).

## Caps

None applied. I considered three.

- **K3, driver-copy sentence.** The abstract says XPM loses 27–62% of its capacity at 128 to 256 B. That range holds for the redirect-only program. With the classifier, the same data give a loss of 0% at 128 B, 32% at 192 B and 49% at 256 B. The sentence before it names the redirect-only program, and the main message survives, so I call it incomplete and not materially misleading.
- **K3, FLASH and OpenNetVM sentence.** It omits that the FLASH result is for one NF and that the baselines use a faster program. It does say "with its slower program" and "in our latest tests", and the claim goes against the authors' own system.
- **K4.** A mixed chain over the mlx5 PMD is the strongest missing baseline. §6.4 says so openly.

## Abstract, sentence by sentence

| Sentence | Verdict | Evidence |
|---|---|---|
| 1–4, background and problem | Accurate as description | The need is argued, not measured. |
| 5, XPM lets compatible NFs share buffers on a stock kernel | Accurate | §3. "Compatible" carries a lot: single segment, single reference, no shared lookup tables. "Native NFs" are in-process callbacks, not AF_XDP applications. |
| 6, transfers ownership and reclaims buffers of a failed OpenNetVM NF | Accurate | §6.6; all 20 trials have zero unaccounted and zero overcounted frames. |
| 7, scope of the study | Accurate and useful | §5. |
| 8, most loss at the NIC receive queue; about 4.1 Mpps at most sizes | Accurate, but joins two campaigns | The loss location comes from the classifier on kernel build 138 (12–13 December). The 4.1 Mpps comes from redirect-only trials on build 149, at five of eight sizes, with two trials each. |
| 9–10, second limit at 128 to 256 B, 27–62% | Accurate for redirect-only, otherwise incomplete | See the first K3 note. |
| 11, 64 and 1518 B do not reveal it; disabling the copying avoids it | Accurate | Table 7 and Figure 5. With copying off, the saturated rate is about 4.0 Mpps. |
| 12, sharing pays off only in some chains | Accurate | Tables 4 and 6. |
| 13, 38–39% more 1518-byte packets | Misleading precision | 39% is the 19 December confirmed ratio. 38% divides by 2.040 Mpps, a rate at which copying **failed** confirmation. The confirmed ratio that day is 53%. §6.2 itself gives 30%, 38% and 55% for the same day. The direction is safe. |
| 14, an adapter uses about half the cycles; neither design leads everywhere | Accurate for the fused adapter | 11.4 against 21.4 thousand cycles. The dedicated adapter uses 77%. XPM leads in 10 of 12 cells of Table 3. |
| 15, trails FLASH by 10–12% and OpenNetVM over AF_XDP by about a quarter | Misleading in part | Arithmetic is right (−10.2, −12.5; −16 to −29 confirmed, −26 to −28 saturated). It says "chains", but FLASH was compared with one NF only. The programs differ, and earlier campaigns gave the opposite order for both baselines. |
| 16, OpenNetVM over its DPDK driver is 1.7–2.1× as fast | Accurate, one session, unmatched program | 6.891/3.234 = 2.13; 5.512/2.911 = 1.89; 5.512/3.234 = 1.70. |
| 17, every buffer accounted for, median gap 92.6 ms | Accurate, weak summary | The gap has two clusters: 51–65 ms for OpenNetVM-only chains (n=5) and 85–103 ms for mixed chains (n=15). The pooled median mostly reflects the trial mix. |

I found no false sentence.

## Numbers I recomputed

| Claim | Paper | Recomputed |
|---|---|---|
| Model constant and worst unfitted cell | 160 ns, 3.7% | 160 ns, 3.66% (redirect, 128 B) |
| Constant predictor on the 4 copying cells | 38–96% | 37.6, 45.9, 93.5, 95.9% |
| Registered IRQ model against constant, first and second set | 10.8 / 9.0 and 29.2 / 28.1% | 10.75 / 9.04 and 29.19 / 28.07% |
| Repeating the archived rate, first set | 7.8% | 7.77% |
| Capacity loss at 128, 192, 256 B, redirect | 27–62% | 27.3, 48.3, 62.3% |
| Rate times p99 RTT against 32,768 frames | +0.2 to +1.0% | 32,819 to 33,098 |
| Ingress drops against missing packets | 13 runs, 1.01–1.17 | 13 runs, 1.010–1.167 |
| Fused adapter cycles at 1518 B | 11.4 against 21.4 k | 11,363 against 21,378 |
| Recovery gap | 92.6 ms, 50.8–103.5 | 92.60 ms, 50.83–103.50 |

The arithmetic is reliable. My concerns are about design and inference.

I could not check the 19 December copying rates, the split-interrupt rates, the TCP results or the added-work experiment beyond summary values, and I found no data for the 12–15 December single-kind rates.

## Strengths

1. **A real intervention.** Six outcomes were registered before the driver flag was changed, and all six hold (Table 7). One extra byte or one flag removes the loss.
2. **A useful diagnostic.** At 192 B, rate times p99 RTT stays within 1% of one port's buffer pool from 2.25 to 3.82 Mpps offered. That is a simple check that others can use.
3. **Honest reporting.** The paper prints its failed registered predictions, a −51% cell, the reversed orders, and the case where its own design loses.
4. **Work is separated from polling.** The paper shows that cycles per second are constant per design and says what the metric really counts (§6.1, §7).
5. **Saturated rates beside loss-limited rates.** This gives the reader a second estimate that does not depend on the search.

## Weaknesses, most important first

### 1. The comparisons with FLASH and OpenNetVM do not support a ranking (Table 9, §6.4)

- XPM runs its classifier; both baselines run a redirect program. In the mixed chain that choice alone changes the saturated rate by 35%, more than any gap in Table 9. Redirect-only XPM was never run here, so the sign of a matched comparison is unknown.
- The order reversed for both baselines. FLASH trailed XPM on 12–13 December, and OpenNetVM over AF_XDP trailed it by 3–6% on 14–15 December.
- §5 states a rule: rank two systems by PDR only when the order repeats in every session. The abstract ranks both anyway.
- XPM's own rate on one chain fell from 4.21 to 3.23 Mpps between campaigns. The paper has not found the cause. An unexplained 23% change in the system under test is larger than the FLASH gap.
- FLASH is a system for chains, and it was tested with one NF.

### 2. Section 4 describes more than it predicts

- **Equation 1.** With low-load demands it underestimates confirmed rates by factors of 1.6 to 7.5 (§6.3.3). It is stated as an upper bound, so the inputs are not usable demands.
- **Registered IRQ model.** It loses to a constant on both sets and to simply repeating the archived rate on the first (Appendix B). These are the paper's only registered capacity predictions across frame sizes.
- **Equation 2.** The held-out test has one informative point. At 250 ns the prediction equals the calibrated baseline. At 400 ns, a model with no measured NF demand, 1/W, already gives 2.50 against 2.351 Mpps (6% error, against 1.8% for H3 and 27% for a constant).
- **Equation 3.** Three fitted rates, then 13 checks, of which nine equal a constant. Only four test the copying term. One of those (classifier, 256 B) uses the size that set the constant.
- **The checks are not fully unused.** The docstring of `copy_path_model.py` says an earlier version fitted a further term from the 128-byte rate. The paper reports that cell as a check and does not mention the earlier version.
- **The line count is untested.** Every size up to 256 B is a multiple of 64, so the data cannot separate ⌈S/64⌉ from S. The steps drawn in Figure 5 have no data between them. A cap of about 3.2 Gb/s fits equally well.
- **The constant has no explanation.** The paper shows that it is not work on the interrupt core and not the copy itself. Equation 3 is therefore a good summary of a measured cap, not a mechanism.

### 3. The model fails outside one configuration, and one failure is understated (§6.3.1)

- §6.3.1 reports one classifier trial on the earlier kernel above the 128-byte copying limit of 3.12 Mpps. By the paper's own rule of more than 5% loss, `ingress-figure.csv` holds four such trials, and **two** exceed the limit: 3.74 and 3.26 Mpps.
- The dedicated adapter saturates at 2.48 Mpps at the same size, 20% below it.
- The text describes "the 77 saturated trials of 25–26 December". Another 18 saturated trials of the copying handoff are left out without a note. Leaving out 1518 B is reasonable. At 256 B they deliver 1.60–1.66 Mpps, 3–6% above the model.
- At 128 B the send queue is almost never full, so the queueing argument does not cover the size that gives the "27%" in the abstract.

### 4. The loss-limited rate is not a stable quantity here (§5, Tables 2 to 4 and 7)

- With copying disabled, XPM confirms 3.31–3.67 Mpps. At only 3.0 Mpps, 4 of 9 fixed trials at 128 to 256 B exceed the loss limit. A rate well below the "limit" fails almost half the time.
- When confirmed rates were replayed on 20 December, XPM passed 13 of 20 trials and the fused adapter also 13 of 20. At that pass rate, five passes in a row happen about 12% of the time.
- In the 25 December campaign, 11 of 35 configurations failed their first confirmation group. Some then repeated the same rate until five passed, and others stepped down 10%. Those rules bias the result in opposite directions.
- Reported ranges cover five trials at one selected rate. No interval covers the limit itself, although it moves by up to 55% between sessions. The paper cites RFC 9971, which targets this problem, and says it was not used.

### 5. The benefit is not shown where the paper says it matters (§6.2, §6.6)

- The motivating chain runs at 16 kpps with 1518-byte frames because of a software AES example that needs 40 µs per packet. Transfer changes nothing there.
- Transfer helps only NFs under about 500 ns per packet. No NF between forwarding and encryption was measured, and the adapters were not run on this chain.
- Supervised recovery is the main remaining reason to use XPM. The adapter was never killed; its behaviour is inferred from source code (§6.1). The paper also says that the same protocol could be added to an adapter.

### 6. The layout may create the main result (§6.3.2)

- One core on a remote NUMA node serves both interrupts. Giving the second interrupt its own core raises the classifier chain from 2.32 to 4.26 Mpps at 64 B, above the 4.1 Mpps headline for the faster program.
- The headline rate therefore describes a placement choice. Redirect-only with split interrupts was not measured.
- The 128-byte adapter comparison also runs with the driver flag at its default. XPM's 30% lead there may be a driver effect and not a design effect.

### 7. Smaller points

- The same classifier chain gives 2.417 and 2.953 Mpps at 128 B on one day (Appendix J), and 2.624 and 2.811 Mpps at 1518 B on another. The first difference is unexplained.
- The metastability discussion cites [3], but no trial lowers the load after a collapse. Hysteresis is inferred from driver source.
- The TCP test loads XPM only above its limit, so it says little about normal sharing.
- One host, one NIC family. Two unexplained host freezes (§7) deserve more than one sentence.

## Desk checks

| Check | Result |
|---|---|
| D1 | Pass. The technical body ends on page 20. The call allows appendices, which reviewers need not read. |
| D2 | Pass for the PDF. No names, and the metadata says "Anonymous Author(s)". |
| D3 | Pass. The AI statement is in §5. |
| D4 | Partly checked. I confirmed that [7], [15], [18] and [23] exist. I did not check the rest. |
| D5 | **Fail as written.** §5 lists a "planned" package and gives no location. |
| D6, D7 | Cannot be checked from the PDF. |

## Questions for the authors

1. What does redirect-only XPM deliver on the three rows of Table 9? This could change the abstract.
2. What caused the fall from 4.21 to 3.23 Mpps? Does the old kernel restore it with the current build?
3. Why do 4 of 9 trials fail at 3.0 Mpps when 3.31 to 3.67 Mpps is confirmed? Is it a start-up loss in 10-second trials?
4. What was the earlier form of Equation 3, and why was it dropped?
5. Do the adapters copy frames at 128 B? What do they deliver with the flag off?
6. After a collapse at 256 B, at what offered rate does the driver leave the copying state?
7. What happens to frames, and to later traffic, when an NF under the stock manager is killed?
8. Did the FLASH baseline use its kernel changes, and does a single forwarder exercise them?

## Fixes most likely to raise the score

1. **C4:** run Table 9 with the redirect program for XPM, in at least two sessions. If that is not possible, remove the ranking from the abstract.
2. **C5:** register Equation 3 now and test it on new cases: 100, 160 and 224 B (which separate lines from bytes), another send-queue size, and split interrupts. The existing split result at 128 B, 3.072 Mpps, already sits just under the 3.12 limit and is a promising sign.
3. **C5:** ramp the load down inside a trial to show or refute hysteresis. The 128-byte surveys near 3.31 Mpps already show both outcomes at one offered rate.
4. **C4:** replace the pass-or-fail limit with a loss curve and an interval over sessions, or use the RFC 9971 search.
5. **C1:** measure one realistic NF of 100–500 ns per packet, and kill an NF under the adapter.
6. **Abstract:** give the copying gain as "30–55%", name the program for "27–62%", say "one NF" for FLASH, and report the two recovery gaps separately.
7. **§6.3.1:** report both trials that exceed the 128-byte limit, the excluded copying trials, and the earlier model version.

## Recommendation

Weak reject. The driver study deserves a paper, and the reporting is honest. The version here still ranks systems that its own rule says it cannot rank, and its models mostly summarise data they have already seen.
