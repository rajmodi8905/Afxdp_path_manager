# First scoring of the rewritten paper, commit 55397886, 27 December 2026

**Rating: 2.5 out of 5, weak reject.** The weighted panel score is 2.95, but two of three
reviewers applied cap K3, which limits the total to 2.5.

Three new AI reviewers graded this version. They had not seen earlier versions, scores, or
reviews. They run on the same model in different roles, so their errors may be correlated.
No human committee member has graded it.

| Reviewer | Weighted | After caps |
|---|---|---|
| Systems | 2.95 | 2.5 (K3) |
| Measurement | 2.95 | 2.5 (K3) |
| Non-specialist | 2.9 | 2.9 |

Panel medians: problem 2.5, novelty 3, design 3.5, evaluation 2.5, modelling 3.5,
presentation 3, reproducibility 3.5.

What the reviewers found in the abstract, and that our data confirmed:

- "Within 4% of a forwarder without NFs" left out a four-NF ONVM chain over AF_XDP, which
  delivers about 10% more than XPM when overloaded.
- "Predicts" described a model that was fitted after the tests.
- "Faster in our tests" left out that XPM ran its slower XDP program, and that an earlier
  campaign gave the opposite order against ONVM.
- The gain over copying did not name the slower XDP program.
- Half of the failure trials end the NF with SIGTERM, so "kill" was too strong.

Commit `3a27f267` corrects these points. The next round grades that version.

Main criticisms that need new measurements:

- No workload shows a benefit over the fused adapter.
- The adapters were not run on the scan, encrypt, and monitor chain, in the failure
  test, or with split interrupts.
- Single-kind chains run XPM's slower XDP program.
- The rate drop after the kernel update is not explained.

Full reviews: [systems](systems.md), [measurement](measurement.md),
[non-specialist](outsider.md).
