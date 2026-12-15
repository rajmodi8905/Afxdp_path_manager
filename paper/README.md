# Paper

## For reviewers

Read `drafts/XPM-SIGMETRICS2027-draft.pdf`, the SIGMETRICS 2027 submission
draft (main text 20 pages, references after). ICDCS is on hold: its draft in
`drafts/` is out of date and was not rebuilt.

The SIGMETRICS draft builds in submission mode (`\placeholdersfalse` in
`main-sigmetrics.tex`): every number is a measured value written by
`analysis/*.py` from the raw per-run records, and the build fails on any
expected, missing or pending value or placeholder figure. There are no blue or
red values left.

What changed on 15 December:
- Frame recovery for killed NFs (owner tags, parking, sweep) and the 20-trial
  NF-kill series on that build (section 7.7). Re-measured on the recovery
  build, ONVM-chain and crossing PDRs changed by -0.6% to +2.6% (section 6).
- One-session ONVM comparison: XPM, stock OpenNetVM with the AF_XDP PMD fixed,
  and as shipped (Figure 5b, c); XPM is on par (1.04-1.06x) with the fixed PMD.
- An independent skeptical review: claims narrowed to the evidence
  (unmodified *OpenNetVM* NFs, each side measured alone, the KNI ratio is not a
  copy cost), the testbed (two EPYC 7302 sockets, SMT off) and the KNI detour's
  configuration disclosed, the model test described as modest.
- Related work extended (NFVnice, ResQ, Shenango, AF_XDP zero copy, packet I/O
  models); every reference checked against its source.

Earlier reviews and answers: `REVIEW_RESPONSE_2026-12-13.md` and
`REVIEW_RESPONSE_2026-12-14.md`. Authors must confirm `common/ai.tex`.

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
