# Sixth blind scoring of the rewritten paper, commit 62d71a30, 29 December 2026

**Rating: 2.5 out of 5, weak reject, limited by cap K3. Weighted before the cap: 3.0.**

Three new AI reviewers graded this version without seeing earlier versions, scores, or
reviews. They run on the same model in different roles, so their errors may be correlated.
No human committee member has graded it. The paper graded here is on `xpm-dec28-paper`.
Two experiments were still running and are not in it: `descriptor-blocks` and the second
session of the single-kind comparison.

| Reviewer | Weighted | After caps |
|---|---|---|
| Systems | 2.8 | 2.5 (K3) |
| Measurement | 3.0 | 2.5 (K3) |
| Non-specialist | 3.1 | 3.1 |

Panel medians: problem 3, novelty 3, design 3.5, evaluation 2.5, modelling 3.5,
presentation 2.5, reproducibility 3.5.

No reviewer found a false abstract sentence. Two found a misleading one, a different one each:

1. "The adapters resumed in none of 27" (systems). The trials do not match those of XPM:
   SIGKILL only, 18 of 27 replacements refused, and 18 of 27 victims host native functions.
2. "On chains of one kind it leads FLASH and OpenNetVM by 6-25%" (measurement). FLASH ran
   as a single forwarder, never as a chain.

We checked the findings against the raw data. These are confirmed and need only text:
both sentences above; the missing condition of "1.7-2.1x"; the 600 ns boundary, which is
about 460 ns at the loss limit; the search resolution, which is 21-25% in four cells of
Table 2 and not at most 12%; the scanner's largest lead, 131% at 256 bytes, which the text
left out; the range of recovery times in Table 13 (1.3-4.4 times, not 1.5-3.5); and the
nearly constant extra time of about 187 ns per packet in the adapters under overload.

Open, and in need of measurements: the adapters in their best interrupt layout, a chain of
several FLASH functions, more sessions on one kernel, and an adapter with a supervisor.

Full reviews: [systems](systems.md), [measurement](measurement.md),
[non-specialist](outsider.md).
