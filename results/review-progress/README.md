# Frozen partial loss/load checkpoint

This is a scalar-only snapshot of **29/32 completed cases**, exported while
collection continued. It is separate from the historical 96-run dataset.
The snapshot contains 725 selected 30-second point records and 145 five-run
summaries. NDR means observed zero loss; PDR uses at most 0.1% loss in every
selected repetition. Latency groups can still have loss, which remains explicit.
Reported intervals are approximate 95% percentile-bootstrap intervals for
five run-level values, not confidence intervals for true NDR/PDR capacity.

`manifest.json` records the snapshot hashes and exact implementation,
controller and reporter revisions. To independently validate selected point
hashes, counts, thresholds, load fractions and repetition identities, then
recompute all summary values and intervals:

```sh
python3 analysis/review_ndrpdr.py results/review-progress
```

Only the Python standard library is needed for this scalar report. This
command re-exports the same tracked summary and report-status files. Do not
request `--cdfs` from this snapshot: raw latency samples and sequence bitmaps
are retained in the server acquisition tree, together with unsuccessful
candidates, source-censored records, failed attempts and restoration evidence.
A full raw-data DOI archive remains unpublished. Neither this snapshot nor
its frozen `running` acquisition status claims that all review experiments
or the 32-case campaign have completed.
