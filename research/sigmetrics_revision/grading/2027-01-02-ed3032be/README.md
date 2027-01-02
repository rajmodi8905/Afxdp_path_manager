# Eighth blind scoring of the rewritten paper, commit ed3032be, 2 January 2027

**Rating: 3.2 out of 5, borderline. No cap applies.**

Three new AI reviewers graded this version without seeing earlier versions, scores, or
reviews. They run on the same model in different roles, so their errors may be correlated.
No human committee member has graded it. This was the only scoring of this version. It is the
highest score of any round so far, and it is not an acceptance prediction. The non-specialist
would still argue for a resubmission.

| Reviewer | Weighted | Caps |
|---|---|---|
| Systems | 3.2 | none |
| Measurement | 3.2 | none |
| Non-specialist | 3.1 | none |

Panel medians: problem 3, novelty 3, design 3.5, evaluation 3, modelling 3.5, presentation 3,
reproducibility 3.5.

No reviewer found a false abstract sentence. All three considered cap K3 and did not apply it. We
checked the findings against the raw data. These are confirmed, and `7e82226e` corrects them:

1. **64 B in the best layouts.** The adapters confirm more at 64 B in the shared layout (3.72 Mpps)
   than in the layout that our rule picks by saturated rate. Against that rate, XPM leads by
   -1 to 25% and not by 20 to 37%. All best-layout sessions are now in one table.
2. **512 B.** XPM confirms 5% less twice, but it passes all six surveys at 4.51 Mpps, where the
   adapters fail all twelve. The paper now says that this order is not certain.
3. **Full payload scan.** The transfer search stepped back 10%, which the text did not say. The gain
   lies between -7 and 9%, and the abstract now says "less than 10%" and not "nothing".
4. **Latency.** "Within 2% at every size" holds for forwarding NFs at one load. With real NFs, the
   p99 RTT of XPM is 6 to 7% above that of the fused adapter.
5. **Trials that we had not reported.** In XPM's best layout, 224 and 240 B deliver 2.3 to 3.8 Mpps in
   overload, so the slow state does not always hold there.
6. **The model and the adapters.** The adapters deliver up to 36% less than Equation 2 predicts. This was
   only in an appendix.
7. **Conditions and wording.** The watchdog sentence applies to SIGKILL, the factor of two for the DPDK driver is
   against XPM's slower program, the adapters had one interrupt core, the single-kind comparison had no
   layout search, and "the kernel path sets the rate" is now a likely cause.

The corrected version has not been scored.

Open, and in need of measurements or work: adapters with a second interrupt core, a mixed chain over the mlx5
PMD, a finer rate search near 512 B, several boots per kernel build, an existing AF_XDP program ported to
both interfaces, and a public location for the artifact. Adapter layouts with split interrupts were not
tried, because such layouts were in use before two host freezes.

Full reviews: [systems](systems.md), [measurement](measurement.md),
[non-specialist](outsider.md).
