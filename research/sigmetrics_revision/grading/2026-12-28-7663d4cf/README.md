# Fifth blind scoring of the rewritten paper, commit 7663d4cf, 28 December 2026

**Rating: 2.9 out of 5, weak reject. No caps applied.**

Three new AI reviewers graded this version without seeing earlier versions, scores, or
reviews. They run on the same model in different roles, so their errors may be correlated.
No human committee member has graded it.

| Reviewer | Weighted | After caps |
|---|---|---|
| Systems | 2.8 | 2.8 |
| Measurement | 2.9 | 2.9 |
| Non-specialist | 2.8 | 2.8 |

Panel medians: problem 2.5, novelty 3, design 3.5, evaluation 2.5, modelling 3,
presentation 3, reproducibility 3.5. No reviewer found a false abstract sentence.

Commit b4321765 addresses the findings that our data confirmed: the copy-path loss is now
given at the same frame size, the classifier's gap to the fused adapter is stated, both
trials above the 128-byte copying limit are reported, and search effects are in an appendix.

Criticisms that need new measurements, and what we are doing about them on 28-29 December:

| Criticism | Experiment |
|---|---|
| Single-kind chains run XPM's slower XDP program | Redirect-only XPM against FLASH and ONVM (`run_same_program.py`), running |
| The copy-state model has not predicted anything new | Frames of 100, 160, 224 and 320 bytes, predictions registered first (`copy-state-predictions.json`) |
| Load was never lowered within a trial | Overload, then a lower rate, sampled every 10 ms (`run_copy_states.py`) |
| No NF costs between forwarding and encryption | Added work of 0-1200 ns per packet on four systems (`run_nf_cost.py`) |
| The motivating chain was not run on the adapters | Two chains of upstream NFs on XPM and both adapters (`run_adapter_workload.py`) |
| No adapter NF was killed | `run_adapter_crash.py` |

Still open: the drop between kernel builds, split interrupts for every system, a second
queue, and where the artifact will be hosted.

Full reviews: [systems](systems.md), [measurement](measurement.md),
[non-specialist](outsider.md).
