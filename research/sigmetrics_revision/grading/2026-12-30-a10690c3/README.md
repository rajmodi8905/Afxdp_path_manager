# Seventh blind scoring of the rewritten paper, commit a10690c3, 30 December 2026

**Rating: 2.5 out of 5, weak reject, limited by cap K3. Weighted before the cap: 2.9.**

Three new AI reviewers graded this version without seeing earlier versions, scores, or
reviews. They run on the same model in different roles, so their errors may be correlated.
No human committee member has graded it. The paper graded here is on `xpm-review3-fixes`.

| Reviewer | Weighted | After caps |
|---|---|---|
| Systems | 2.9 | 2.5 (K3) |
| Measurement | 2.9 | 2.5 (K3) |
| Non-specialist | 3.0 | 3.0 |

Panel medians: problem 2.5, novelty 3, design 3.5, evaluation 2.5, modelling 3.5,
presentation 2.5, reproducibility 3.

No reviewer found a false abstract sentence. All three question the same one, and two apply
the cap for it: "a model of the driver's packing, fixed in advance, predicts its rate within
1.0% at six new sizes". We checked the findings against the raw data. These are confirmed:

1. **The six sizes were not new to the model.** It depends on the size only through
   ceil(S/16), and each of the six shares that count with a size measured before. The one
   size with a new count, 136 B, gave no usable trial. The trials are in
   `december29-descriptor-blocks.csv`, which was missing from the files that the reviewers got.
2. **Table 3 left out a session.** The interrupt test of 29 December also ran the shared
   placement. XPM trails by 4.4% at 64 B and leads by 6.1% at 1518 B.
3. **The recovery gap is mostly a polling interval.** XPM's library waits in steps of 1 ms and
   the stock one in steps of a second. With the stock interval our earlier build needed 2.07 s,
   about as long as the adapter with the watchdog (2.2 s).
4. **Table 13 ran off its page**, which hid the outcomes of the layout tests, two of which failed.
5. **One rate had the wrong unit.** The encryption chain delivers 15.7 kpps and not 20.9, which is the
   offered rate. It is the same for all three systems.
6. Smaller ones: the doubling holds at 1518 B, the 460 ns limit holds at the loss limit, the
   89 ms of the abstract was not in the body, and XPM polls on 9 cores against 7 and 5.

These need only text and are corrected in the next version. That version has not been scored.

Open, and in need of measurements: an adapter with XPM's polling intervals, a packing count
that no earlier size had, a copy with prefetching, a second session of the best layouts, and
the inspecting program in a mixed chain. An adapter layout with split interrupts was not tried,
because such layouts were in use before two host freezes.

Full reviews: [systems](systems.md), [measurement](measurement.md),
[non-specialist](outsider.md).
