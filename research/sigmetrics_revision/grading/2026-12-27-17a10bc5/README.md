# Regrade of commit 17a10bc5, 27 December 2026

**Rating: 2.5 out of 5, weak reject.** The weighted total is 2.8. Cap K3 lowers it.

Three new AI reviewers graded the first corrected version with
[RUBRIC.md](../RUBRIC.md). They saw no earlier review or score. They are the same
AI model in different roles, and no human committee member has graded the paper.

| Reviewer | Weighted | After caps |
|---|---|---|
| Systems | 2.8 | 2.5 (K3) |
| Measurement | 2.7 | 2.5 (K3) |
| Non-specialist | 2.7 | 2.7 |

The K3 findings we confirmed and then corrected in `b38c5dde`:

- The abstract gave 3.75 to 4.00 Mpps without saying that it holds only when
  packets go from OpenNetVM NFs to native ones.
- It gave the 1518-byte lead over the adapter without the replay that favoured
  the adapter.
- The interrupt model divided by CPU totals that differ from the trial length.

Full reviews: [systems](systems.md), [measurement](measurement.md),
[non-specialist](outsider.md).
