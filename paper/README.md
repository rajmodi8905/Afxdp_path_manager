# Paper

## For reviewers

Read the compiled drafts in `drafts/`:

- `drafts/XPM-SIGMETRICS2027-draft.pdf`: the main target (16 of 20 pages).
- `drafts/XPM-ICDCS2027-draft.pdf`: the backup (10 of 11 pages).

They were built from the source in this directory as committed. The final benchmark campaign is still running, so:

- **Blue numbers are expected values,** not measurements. Each will be replaced by the measured value from the campaign.
- **Red `[pending: …]` notes** mark results whose experiment has not run yet; the note says what will be measured.
- **Figures watermarked "EXPECTED VALUES"** have no data yet and will be redrawn from the campaign.
- Everything else (black numbers and unwatermarked figures) is measured and was verified against the campaign's evidence hashes; `generated/provenance.json` lists the records behind every result.

`REVIEW_RESPONSE_2026-12-13.md` answers the 13 December review point by point and lists the experiments still to run.

Please review the argument, structure, claims, wording and figures. Comments on the blue values are most useful if they question whether a claim would still hold if a value came out differently.

One shared body, two venue versions:

| File | Venue | Format and limit |
|---|---|---|
| `main-sigmetrics.tex` | ACM SIGMETRICS 2027, winter cycle (main target): abstract 4 Jan 2027, paper 11 Jan 2027, 23:59 AoE | `acmart` `acmsmall,screen,review`; 20 pages + references; GenAI use disclosed in Methods |
| `main-icdcs.tex` | IEEE ICDCS 2027 (backup): abstract 6 Jan 2027, paper 13 Jan 2027 | IEEE conference template, 10 pt, two columns; 11 pages **including** references and the "Use of AI Disclosure" section |

Both venues forbid concurrent submission: the paper goes to one of them.

- `body/` holds the shared text (`content.tex` lists the sections); `sections/eval-*.tex` hold the evaluation subsections.
- `common/macros.tex` defines `\res{key}`: every measured number comes from `generated/*.tex`, written by `analysis/*.py` from the raw per-run records.
- `common/placeholders.tex` gives an **expected** value for each key the final campaign has not produced yet. It never overrides a measured value, and while `\placeholderstrue` (in `common/macros.tex`) expected values print in blue. `analysis/make_placeholder_figs.py` draws watermarked "EXPECTED VALUES" figures for figures whose data are missing; `analysis/make_paper_data.py` overwrites them with measured figures.
- `figures/src/make_diagrams.py` draws the three schematic figures (architecture, frame-ownership states, model stages) following the diagram-design skill's grammar, writes one HTML page per figure to `figures/src/`, and prints each to a vector PDF in `figures/` through headless Chrome: `python3 figures/src/make_diagrams.py figures --pdf`. The model-stages figure appears only in the SIGMETRICS version.
- Before submission: regenerate everything from the final campaign and set `\placeholdersfalse`. The build then fails on any expected value, missing value, pending note or placeholder figure (a figure with a sibling `.expected` file), so a clean PDF can only come from verified data. Every author must also confirm `common/ai.tex`.

Build (from this directory):

```bash
tectonic -X compile main-sigmetrics.tex
tectonic -X compile main-icdcs.tex
```
