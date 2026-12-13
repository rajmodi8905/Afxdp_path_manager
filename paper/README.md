# Paper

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
- Before submission: regenerate everything from the final campaign, check that no blue value or watermarked figure remains, set `\placeholdersfalse`, delete the obsolete lines of `placeholders.tex`, and have every author confirm `common/ai.tex`.

Build (from this directory):

```bash
tectonic -X compile main-sigmetrics.tex
tectonic -X compile main-icdcs.tex
```
