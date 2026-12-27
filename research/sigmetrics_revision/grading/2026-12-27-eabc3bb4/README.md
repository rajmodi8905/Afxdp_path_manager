# Final review of the XPM paper, 27 December 2026

**Rating: 2.5 out of 5, weak reject.** Do not submit this version.

- **Version:** commit `eabc3bb4`, [PR #4](https://github.com/rajmodi8905/Afxdp_path_manager/pull/4), 25 pages.
- **Method:** three independent AI reviewers graded the PDF with
  [RUBRIC.md](../RUBRIC.md). They did not see earlier reviews, each other, or the
  author-side score. Claude, who helped write the paper, then checked their main findings
  against the data. No human committee member has graded it.
- **Limits:** SIGMETRICS publishes no score scale. The weights and caps are
  ours. The three reviewers are the same AI model in different roles, so their
  agreement is weaker evidence than three people agreeing.

## 1. Scores

| Criterion | Weight | Systems | Measurement | Non-specialist | **Panel** | Author side (not counted) |
|---|---|---|---|---|---|---|
| Problem and significance | 15% | 2.0 | 2.5 | 2.5 | **2.5** | 2.5 |
| Novelty | 20% | 2.5 | 2.5 | 2.5 | **2.5** | 3.0 |
| Design and correctness | 10% | 3.5 | 3.5 | 3.0 | **3.5** | 3.5 |
| Evaluation soundness | 25% | 2.0 | 2.0 | 2.5 | **2.0** | 3.0 |
| Modelling and insight | 15% | 3.0 | 2.5 | 3.0 | **3.0** | 2.5 |
| Presentation | 10% | 2.5 | 2.5 | 2.5 | **2.5** | 3.0 |
| Reproducibility and integrity | 5% | 2.5 | 2.5 | 3.0 | **2.5** | 4.0 |
| **Weighted total** | | 2.5 | 2.5 | 2.7 | **2.6** | 3.0 |
| **After caps** | | 2.5 | 2.5 | 2.5 | **2.5** | 3.0 |

Cap K3 holds for all three reviewers: the abstract leaves out conditions that
change its claims.

**This is not a drop from Harsh's 3.0.** That score used no weights or caps. The
author-side score is 3.0 on this rubric too. The panel is lower because it found
problems that both of us missed, listed in section 3.

## 2. What is good

1. **The driver copy path (Table 9).** Six outcomes were registered before the
   test, and all six held. All three reviewers call this the best analysis or one of the best parts.
2. **The ownership and recovery design (Sections 3.2 to 3.4).** The states and
   fault model are clear, and all 20 crash trials balance.
3. **Open reporting in the body.** The paper prints a session it loses by 51%,
   a replay that favours the adapter, and a model that a constant beats.
4. **The numbers regenerate.** The two reviewers with data recomputed the main
   figures, and all matched.

## 3. Problems, most serious first

All were checked against the paper and `reproduce/inputs/`.

### P1. Section 6.4 contains a false statement. This is our mistake.
The paper says we did not repeat the ONVM baseline on the later kernel. We did,
on 26 and 27 December. The sentence was true when written. Our commit `f62b397c`
then added the new data and left the sentence. The new results are worse for XPM:

| Chain | XPM (Mpps) | Baseline (Mpps) | XPM against baseline |
|---|---|---|---|
| 1 ONVM NF, 64 B | 3.234 | 3.858, ONVM on AF_XDP | −16% |
| 1 ONVM NF, 1024 B | 3.234 | 4.410, ONVM on AF_XDP | −27% |
| 4 ONVM NFs, 64 B | 3.234 | 4.042, ONVM on AF_XDP | −20% |
| 4 ONVM NFs, 1024 B | 3.062 | 4.287, ONVM on AF_XDP | −29% |
| 1 native NF, 64 B | 3.751 | 4.180, FLASH | −10% |
| 1 native NF, 1024 B | 3.752 | 4.287, FLASH | −12% |

XPM ran the slower classifier program in these runs, so they compare two XDP
programs as well as two systems. A rerun with matching programs is queued.
**Submitting the current sentence would be misreporting.** Correct it now and
publish these rows, whatever the rerun shows.

### P2. The main motivation does not hold on our network card
The introduction needs the card to stay on its Linux driver, and presents the
2.1× gap as the price. NVIDIA's DPDK driver for this card also keeps the Linux
driver: the [DPDK guide](https://doc.dpdk.org/guides/platform/mlx5.html) says the
kernel modules must stay loaded and bound, and
[an earlier version](https://doc.dpdk.org/guides-20.11/nics/mlx5.html) says the kernel
interfaces remain functional. So stock ONVM already meets that requirement at
2.1× the speed. Leaving selected traffic to the host would still need flow rules,
which we have not tested. The paper never runs the mixed adapter on that driver
and does not say so.

### P3. The motivating workload shows no gain
In the scan, encrypt, and monitor chain, copying and transfer have the same
capacity (Table 5). The encryptor is the bottleneck. The adapter was not tested
on this chain. Host TCP was tested only with XPM idle or overloaded.

### P4. The abstract omits conditions
- **Small frames:** it gives 3.08 Mpps at 128 B. Table 9 shows 2.04 at 192 B and
  1.41 at 256 B.
- **Adapter lead:** the 6 to 8% lead leaves out the 20 December replay, where
  the adapter passed 5 of 5 trials and XPM 3 of 5. It also leaves out that the order
  changes at the other three sizes.
- **3.75 to 4.00 Mpps:** this is the best of the three sessions in Table 4.
- **Copying gain:** 39 to 53% was measured with the classifier. The rate one
  sentence earlier uses the redirect program.

### P5. Some headline margins depend on the search
- **1518 B adapter comparison:** XPM's search tried nine rates and ended with a
  0.5% bracket. The fused adapter's tried five and ended at 2.9%. Section 5 says
  the rules were the same. With an equally fine search, the lead could be as
  small as 4.9% and not 7.9%.
- **The 53% copying gain:** copying passed four of five trials at 2.040 Mpps,
  then the rule cut it to 1.836. Against 2.040 the gain is 38%.
- **Same setup, same day:** the classifier chain at 1518 B is 2.811 Mpps in
  Table 1 and 2.624 in Table 3. That 7% gap is as large as the adapter lead.

### P6. The interrupt result uses a low control
The 64 B control is 2.32 Mpps. The same program gives 2.81 to 3.01 elsewhere, so
the gain is about 41 to 52% and not 84%. At 128 B the gain is 4% in one session,
which is within session noise. The paper does not name the XDP program. It was
the classifier.

### P7. "1.9× the CPU cycles per packet" counts polling cores
Cycles per packet times packet rate is constant: about 28 billion cycles a
second for XPM and 15 for the fused adapter, at every size. The ratio compares how many
cores poll. Say that, or measure useful work.

### P8. The interrupt model adds no prediction
On the first eight cases its error is 10.8%. A constant gives 9.0%, and reusing
the earlier measured rate gives 7.8%. The paper omits the last comparison.

### P9. Smaller problems
- One native NF at 64 B is 3.96 Mpps in Section 6.4 and 4.67 in Section 6.5, with
  no explanation.
- The 20 December replay also has runs without interrupt isolation. At 64 B the
  adapter passed 3 of 3 and XPM 1 of 3. The paper does not mention them.
- Section 8 says FLASH uses "in-process rings". Its
  [README](https://github.com/networkedsystemsIITB/flash) describes separate NFs.
- `mbuf` is never defined, PMD is never expanded, and PDR is used before its definition.
- The main results are named by date, which readers found hard to follow.

## 4. Desk checks

| Check | Status |
|---|---|
| D1 length | Pass. The body ends on page 20 |
| D2 anonymity | The PDF passes. The artifact fails, because `.gitmodules` names a personal account and the repository is public |
| D3 AI disclosure | Pass |
| D4 references | Sampled DOIs are correct. The FLASH sentence needs a fix |
| D5 release declaration | Open. No hosting location yet |
| D6 senior reviewer nomination | Open |
| D7 abstract registration | Due 5 January, 17:29 IST |

## 5. How to raise the score

The estimates are the author side's, not the panel's.

**Text only, no hardware. Estimate: 2.8.**
1. Correct Section 6.4 and report the new ONVM and FLASH results (P1).
2. Rewrite the introduction and Section 6.4 so they do not claim that only XPM keeps
   the Linux driver. Lead with what XPM adds: shared frames across two runtimes,
   a choice of XDP program, and crash recovery (P2).
3. Add the missing conditions to the abstract (P4).
4. Disclose the different 1518 B searches, the control problem, and what the cycle
   count means (P5 to P7).
5. Fix the smaller problems, and lead the analysis with the driver copy path
   and not the interrupt model (P8, P9).

**Hardware, when the testbed is back. Estimate: about 3.1 if results are favourable.**
1. Finish the queued runs: matching XDP programs, and adapter sessions 2 and 3.
2. Run the adapter on the scan, encrypt, and monitor chain, and in the crash
   test. If the adapter does not recover and XPM does, that is the best reason to use XPM.
3. Run the mixed adapter on the mlx5 driver, or state clearly that it was not run.
4. Measure TCP with XPM at 50% and 80% of its capacity.
5. Repeat the interrupt test with a control that matches the other sections.

## 6. Recommendation

Correct the text first, then register the abstract by 5 January, 17:29 IST. Decide on the
full paper before 12 January, 17:29 IST, using the new results. A Reject bars
resubmission to SIGMETRICS for 12 months, so submitting a weak version has a
real cost. If the adapter also recovers from crashes, or P1 is still
unfavourable with matching programs, waiting for a later deadline is the better choice.

The full reviews are beside this file: [systems](systems.md),
[measurement](measurement.md), [non-specialist](outsider.md).
