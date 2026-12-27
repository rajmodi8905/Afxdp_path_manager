# Second blind scoring of the rewritten paper, commit 3a27f267, 28 December 2026

**Rating: 2.5 out of 5, weak reject.** The weighted panel score is 2.85, but two of three
reviewers applied cap K3, which limits the total to 2.5.

Three new AI reviewers graded this version without seeing earlier versions, scores, or
reviews. They run on the same model in different roles, so their errors may be correlated.
No human committee member has graded it.

| Reviewer | Weighted | After caps |
|---|---|---|
| Systems | 2.7 | 2.5 (K3) |
| Measurement | 2.85 | 2.5 (K3) |
| Non-specialist | 2.85 | 2.85 |

Panel medians: problem 2.5, novelty 3, design 3.5, evaluation 2.5, modelling 3,
presentation 3, reproducibility 3.

Both caps concern one abstract sentence. It gave the gap to ONVM over AF_XDP, but not that
ONVM over the NIC's own DPDK driver is about twice as fast as XPM.

Findings that our data or sources confirmed, and that commit 31c2b17d addresses:

- The abstract sentence above.
- A 2022 user report already describes the mlx5 rate drop at 128 and 256 bytes and the
  workaround. The paper did not cite it.
- In overloaded 192-byte trials, throughput times p99 delay equals one port's buffer pool to
  within 1%. The paper had not noticed this, and it explains why the slow state lasts.
- The constant of 160 ns per cache line is too large to be the time of a memory copy.
- The paper said that it reports every adapter session, but left out the classifier rates of
  19 December.
- The ranking of the interrupt model against its baselines depends on which session supplies
  the baseline.

Main criticisms that need new measurements:

- XPM's own rates fell 20-29% after the kernel update, with no cause found.
- Single-kind chains run XPM's slower XDP program.
- The adapters were not run on the scan, encrypt, and monitor chain, or in the failure test.

Full reviews: [systems](systems.md), [measurement](measurement.md),
[non-specialist](outsider.md).
