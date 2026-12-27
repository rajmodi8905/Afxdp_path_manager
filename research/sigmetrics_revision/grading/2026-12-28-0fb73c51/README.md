# Fourth blind scoring of the rewritten paper, commit 0fb73c51, 28 December 2026

**Rating: 2.9 out of 5, weak reject. No caps applied.**

Three new AI reviewers graded this version without seeing earlier versions, scores, or
reviews. They run on the same model in different roles, so their errors may be correlated.
No human committee member has graded it.

| Reviewer | Weighted | After caps |
|---|---|---|
| Systems | 2.8 | 2.8 |
| Measurement | 2.9 | 2.9 |
| Non-specialist | 2.9 | 2.9 |

Panel medians: problem 2.5, novelty 3, design 3.5, evaluation 2.5, modelling 3,
presentation 3, reproducibility 3.5. No reviewer found a false abstract sentence.

Findings that our data confirmed, and that commit 7663d4cf addresses:

- The 19 December repeat of the generator-batching test had no effect. An earlier draft
  reported it, commit 55397886 dropped it, and the paper kept only the favourable result.
- Latency and cycles against stock ONVM on the mlx5 driver were measured but not reported.
  The p99 RTT of XPM is about twice as high at a common load.
- "At least 38%" for transfer over copying is not a lower bound. The search leaves room for 30%.
- The 16% gap to ONVM over AF_XDP comes from a search back-off. Overloaded rates give 26-28%.
- One XPM NF was faster than FLASH on 12-13 December, in separate runs.
- The model's separate copying stage conflicts with adding its demand on the interrupt core.
- The abstract left out 128 bytes and held too many numbers.
- With driver copying disabled, 7 of 18 trials at 3.0 Mpps still exceed 0.1% loss.

Main criticisms that need new measurements:

- XPM's own rates fell 19-23% between the December campaigns, with no cause found.
- Single-kind chains run XPM's slower XDP program.
- The adapters were not run on the scan, encrypt, and monitor chain, or in the failure test.
- No NFs with costs between forwarding and encryption were measured.
- The paper does not say where the artifact will be hosted.

Full reviews: [systems](systems.md), [measurement](measurement.md),
[non-specialist](outsider.md).
