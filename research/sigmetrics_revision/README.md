# XPM SIGMETRICS 2027 evidence audit

The one-day P0 pass uses the 381-line execution brief provided by the authors and the 20-page [input PDF](../../paper/drafts/XPM-SIGMETRICS2027-draft.pdf) from `e3dbb583bdc210ca3d7a428f5f8e6a49630c109d`. The PDF SHA-256 is `c87b32bae5f982419b0e5972e5807e57618fb60828eb0bbc1ddceef18aa814fa`. See [progress](progress.md), the [claim ledger](claim_ledger.csv) and the [revised paper](../../paper/drafts/XPM-SIGMETRICS2027-one-day-review.pdf).

The immutable acquisition is `6dbdf3b587231445c0c00a5a56b5169ff7ce819d`. `git archive` that commit's `results/paper-evaluation` into a new directory and use `results-paper` under the extracted tree as `RAW`. The working checkout and older result directories are left in place. Use no privileged command for the offline audit.

```sh
python3 scripts/verify_release.py --sources --archive "$RAW"
bash paper/analysis/regenerate.sh "$RAW" "$OUT" --no-figures
python3 research/sigmetrics_revision/audit_archive.py "$RAW" "$AUDIT_OUT"
```

Historical labels such as `e1-copy-crossing` are acquisition names from December 2026. Work-package IDs in the tracker come from the new brief. Validate source and binary identities before comparing across those names.

The [E1 report](campaigns/e1-historical/report.md) gives commands for extracting the private, hash-verified raw NIC and generator records, regenerating its data and rebuilding the figure. The compact E1 CSV is sufficient to regenerate the plot and LaTeX macros when raw host logs are unavailable. Use the existing plotting environment with Matplotlib. The revised paper compiles from `paper/` with the existing Tectonic toolchain.

```sh
RTE_SDK=/path/to/built/pinned/dpdk make test
RTE_SDK=/path/to/built/pinned/dpdk bash research/sigmetrics_revision/campaigns/c0-drop-window/reproduce.sh
```

The C0 test uses local child processes and generates no network traffic. Review [the environment](environment/platform.md) for local builds and the historical CPU allocation. The private evidence directory and binary artifacts can contain host details, so use the compact records for sharing.
