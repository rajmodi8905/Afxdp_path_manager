# Double-anonymous submission checklist

The paper source (`paper/main-sigmetrics.tex`) already uses
`acmart` with `review,anonymous` and contains no repository URL.
The repository itself still identifies its owners, so reviewers must
receive an anonymized mirror, not this repository.

1. Make this repository private for the review period, or keep it
   public only if the venue allows it.
2. Publish an anonymized mirror (for example anonymous.4open.science)
   of a tagged commit, with these terms replaced:
   - the GitHub owner of this repository (appears in `reproduce/README.md` links),
   - the GitHub owner of the DPDK fork (appears in `.gitmodules`),
   - the testbed host name used in `bench/config/*.env` and harness defaults.
3. Check the mirror's file list for `paper/` drafts and review notes;
   exclude anything that is not part of the artifact.
4. Strip PDF metadata (`exiftool -all= paper.pdf` or `qpdf --linearize`)
   and confirm no author name appears in the PDF properties.
5. Cite the mirror URL, not this repository, in the paper and the
   artifact appendix.

`docs/dpdk-sdk.patch` records the SDK change with a neutral author line.
The submodule URL in `.gitmodules` is left unchanged so that clones and
the pinned build keep working; the mirror replaces it.
