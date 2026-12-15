# SIGMETRICS paper

- [Submission source](main-sigmetrics.tex)
- [Compiled paper](drafts/XPM-SIGMETRICS2027-draft.pdf)
- [Tables and evidence](../results/README.md)

Build from this directory with `tectonic -X compile main-sigmetrics.tex`. The submission entry point fails when a required measured value or figure is missing.

## Regenerate the evaluation

The acquisition is pinned to commit `6dbdf3b587231445c0c00a5a56b5169ff7ce819d` on the [evidence branch](https://github.com/rajmodi8905/Afxdp_path_manager/tree/final_branch_with_results/results/paper-evaluation). From the repository root:

```sh
git fetch origin final_branch_with_results
evidence=$(mktemp -d)
git archive 6dbdf3b587231445c0c00a5a56b5169ff7ce819d results/paper-evaluation |
  tar -x -C "$evidence"
raw="$evidence/results/paper-evaluation/results-paper"
python3 scripts/verify_release.py --archive "$raw"
paper/analysis/regenerate.sh "$raw" /tmp/xpm-paper-data --no-figures
```

Omit `--no-figures` to regenerate the plots with NumPy and Matplotlib installed. The exporters read the archived per-run records and write tables, macros and provenance. PDF plot metadata may differ between builds. See [the campaign protocol](../docs/paper-final-campaign.md) for hardware settings.
