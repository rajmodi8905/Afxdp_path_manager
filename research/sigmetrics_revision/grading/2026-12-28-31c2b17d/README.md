# Third blind scoring of the rewritten paper, commit 31c2b17d, 28 December 2026

**Rating: 2.5 out of 5, weak reject.** The weighted panel score is 2.9, but two of three
reviewers applied cap K3, which limits the total to 2.5.

Three new AI reviewers graded this version without seeing earlier versions, scores, or
reviews. They run on the same model in different roles, so their errors may be correlated.
No human committee member has graded it.

| Reviewer | Weighted | After caps |
|---|---|---|
| Systems | 2.7 | 2.5 (K3) |
| Measurement | 2.9 | 2.5 (K3) |
| Non-specialist | 2.8 | 2.8 |

Panel medians: problem 2.5, novelty 3, design 3.5, evaluation 2.5, modelling 3,
presentation 3, reproducibility 3.

The caps concern the abstract's claim that a backlog fills the buffer pool at 128 to 256 bytes, so
that the slow state lasts as long as the load does. The evidence covers 192 bytes for the pool,
and 192 and 256 bytes for the full send queue.

Findings that our data or sources confirmed, and that commits 31ffd1d3 and 0fb73c51 address:

- The abstract sentence above. The claims are now limited to 192 and 256 bytes.
- At 128 bytes the send queue is almost never full, and copying can stop near the limit.
- The paper attributed the 160 ns per cache line to the NIC's descriptor handling. A
  transmit-only test on another mlx5 NIC is about five times faster, which contradicts this.
- One earlier 128-byte trial delivered more than the model allows. It is now reported.
- Table 1 gave the wrong dates and kernel for three rows of Table 8.
- The December 12-13 FLASH comparison used two XPM NFs against one FLASH NF. The paper did not
  say so, and presented it as a second session of the one-NF comparison.
- The paper had no stated rule for when a difference in PDR counts as a ranking.
- A 2023 study of the same driver was not cited.

Main criticisms that need new measurements:

- XPM's own rates fell 19-23% between the December campaigns, with no cause found.
- Single-kind chains run XPM's slower XDP program.
- The adapters were not run on the scan, encrypt, and monitor chain, or in the failure test.
- Queue occupancy was inferred from delay and not sampled.

Full reviews: [systems](systems.md), [measurement](measurement.md),
[non-specialist](outsider.md).
