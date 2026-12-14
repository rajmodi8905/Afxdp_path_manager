# Response to the experiment review of 14 December 2026

Review: `PAPER_EXPERIMENT_REVIEW_2026-12-14.md` (Harsh), audited paper `7e05951`
and experiment branch `77d771e`. This response covers the SIGMETRICS draft only;
the ICDCS version is on hold and was not changed.

Every number below was re-derived from the campaign records by
`paper/analysis/make_paper_data.py` and `paper/analysis/copy_attribution.py`.
All of the reviewer's figures reproduced exactly (51%/35% vs KNI at the common
rate, 2.56x/3.14x vs FLASH, 2,836/20,532/1,267 cycles in the matched stage,
1,288 -> 4,990 cycles over the chain, C1 aggregate misses -42 to -76%, C1 total
cycles within 0.1%, C1 loss 65-69% vs 49-52%). No previously published value
changed.

## Changed in the paper

| Review point | Change |
|---|---|
| C1 cycle result is overload efficiency, not CPU saving | `eval-zc.tex`: states that total DUT cycles differ by at most 0.1%, so zero copy delivers more packets in the same CPU time; gives absolute goodput (2.78 -> 4.02 Mpps at 64 B, 2.45 -> 4.07 at 1024 B); reports aggregate misses (-42 to -76% per second) next to per-packet misses; table caption gives both builds' loss at 8 Mpps (65-69% and 49-52%). At 1 Mpps: same CPU, fewer misses, and we say our forwarding NFs do not show whether a cache-hungry NF benefits. |
| Crossing uses more CPU than KNI at light load | `eval-crossing.tex`, new paragraph "CPU cost at light load": at the common rate XPM holds 8.9 vs 5.9 core-equivalents and spends 51% more cycles per delivered packet with 35% fewer misses; 48-50% / 43-47% at 512 and 1024 B. 128 B is left out because its anchor rates differ by 13%. The per-core-at-PDR result (6.1x) stays, labelled as near-capacity. |
| FLASH CPU and cache costs | `eval-flash.tex`: the two-NF chain spends 2.56x FLASH's cycles per delivered 64 B packet at PDR and 3.14x at half PDR; labelled as two NFs against one, pricing XPM's extra stages rather than a copy. |
| "Placement alone" in the chain section | `eval-chains.tex`: now "that layout", noting it also changes the CPU budget and the generator's queue count, and that we did not isolate the NUMA effect. Cycles per delivered packet over chain length added (native 1,288 -> 4,990, ONVM 2,836 -> 4,990). |
| Batching A/B is a separate intervention | `eval-crossing.tex`: "in a single paired A/B test at 3.2 Mpps offered, separate from the campaigns above". |
| E1 measures the whole copying hand-off | `eval-crossing.tex`: the switch changes frame allocation and return as well as adding the copy, so it measures the whole copying hand-off of a per-port-pool design. |
| Abstract must not rest on a cross-build ratio | Abstract and conclusion now cite `o2a-vs-copy-same-build-1024`, produced only from E1z (transfer re-measured on the copying run's build). Until E1z lands it prints in blue as an expected value; a submission build refuses it. The crossing section keeps the cross-build E1 numbers, stated as such, with E1z pending. |
| E4 unscheduled, narrow the kernel claim | `discussion.tex`: the pending E4 marker is gone; we claim only that the NIC stays under its kernel driver, not that kernel services keep their performance while a chain runs. |
| Polling cost belongs in the limitations | `discussion.tex`, new "CPU cost of polling": more packets per core near capacity, more cycles per packet than KNI and single-NF FLASH at light load; adaptive polling is future work. |
| C1 pairing used permissive `zip()` | `copy_attribution.py` now requires five distinct repetitions per case and, for every pair, the same repetition number, frame size, offered rate and profiled event. All 24 C1 cases pass. |
| Provenance for follow-ups | `generated/copy-provenance.json` now lists the sha256 of all 240 selected C1 point records and the pairing rule. |
| Ratios from unrounded values | Valid: 15 printed ratios differed in the last digit when recomputed from unrounded medians (e.g. O2A vs KNI at 128 B 7.8x -> 7.9x, transfer vs copy at 1024 B 1.49x -> 1.48x, ONVM vs the AF_XDP PMD 6.90-7.91x -> 6.92-7.87x). `make_paper_data.py` now keeps the unrounded value of every number (`exact`) and computes every ratio, gap and range from it; all changes are in the last printed digit. |

## Planned, needs hardware

| Review point | Plan |
|---|---|
| E2: old and fixed PMD in the same epoch | The fixed-PMD run (E2) is running in tonight's follow-up sequence. When the sequence ends I will re-run the unfixed PMD (`--kinds onvm-af-xdp`, same isolation, same generator) as a separate step, so both PMDs are measured in the same follow-up period. The matched section will be rewritten from the same-epoch pair. If the fix closes the gap, the 7.7x headline is narrowed to the legacy PMD, as the reviewer asks. |
| E2: ordering-only vs reaping-only | Not planned: it needs two more PMD builds. The paper will attribute the gap to the combined TX fix, not to either change alone. |
| E1z | Queued last in tonight's sequence (64 and 1024 B, zero-copy crossing on the E1 build). The abstract's copy ratio switches to it automatically. Interleaved common-load runs of both modes are not planned. |
| E3 | The predicted knee and bottleneck core will be computed from the demand profile (e3d) and committed before the spin sweep (e3s-*) is analysed. Residuals will be reported; if the test fails, the model is presented as qualitative, as the paper already says. The IRQ perturbation was dropped and the paper says so. |
| E6 | Done (`eval-failure.tex`): all 20 trials reported, none failed or censored; frame-conservation (20/20) and restart (20/20) counts; the 100 ms series resolution is stated and the detection claim is limited to it. No separate no-kill control: within each trial the loss measured from the receive series' gap matches lost/offered packets to within 11 ms, so the loss is confined to the outage. The series runner's kill timestamps were overwritten by the trial output, so the breakdown starts at the manager's first reaction rather than the signal. |
| E5 | Stays a correctness check at 100 pps; the paper does not use it for efficiency. |

## Not adopted

| Review point | Reason |
|---|---|
| Kernel-bypass ONVM in the main result | Author decision: the mlx5 (kernel-bypass) result stays in Limitations with its numbers (7.11 Mpps, 3.0 core-equivalents at 64 B, one NF), because it answers a different question (taking the NIC from the kernel). The reviewer's cycle figures for it are consistent with that text. |
| Two-NF FLASH chaining on a FLASH-enabled kernel | Out of scope by author decision: the evaluation uses the vanilla FLASH release on the stock kernel, and no kernel changes are made on the test host. The paper says it compares against single-NF FLASH and does not evaluate FLASH's own chaining. |
| Source-limited flags for DPDK l2fwd and XDP_TX | Those two systems do not appear in the paper. |
| Rebuild both PDFs | Only the SIGMETRICS draft is maintained for now. |
