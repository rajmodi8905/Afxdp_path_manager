# Revision campaign (December 2026)

Fixes from the PR #3 re-review, measured on amma with one build and one kernel.

State as of 22 Dec 2026, 01:00 IST:

- Code, harness and paper fixes are on branch `xpm-clean-release-fixes`.
  Local tests pass (`make test`, 90/90 on amma before the last header-only commits).
- amma stopped answering at about 00:05 IST on 22 Dec while idle on the NICs
  (no XDP attached, no traffic). Nothing below has run on hardware yet.

## Order of work on amma

1. `amma-setup.sh` as `raj.modi`: pull, build the manager, NFs, ceiling baselines and
   adapter host, stage `~/xpm-next/fix-inputs`, run local tests and provenance checks.
   The adapter build root `bench/.build/onvm_af_xdp` is a copy of the P4 checkout's
   repaired-PMD build (stock manifest, `pmd/fixed`, `upstream`); provenance checks pass on it.
2. Qualification only: `sudo systemd-run ... run_e2.py --qualify-only --session 1`
   with `XPM_HARNESS=XPM_ADAPTER_HARNESS=~/xpm-next/release-fixes`,
   `XPM_ADAPTER_INPUTS=~/xpm-next/fix-inputs`,
   `XPM_RESULTS=~/Afxdp_path_manager/bench/results`.
3. `revision-sequence.sh` under systemd as root, in priority order:
   revision checks, E2 session 1, single-queue ceilings, E2 session 2,
   fixed-rate replay, E2 session 3, C1 recovery. About 16 hours. Progress is in
   `~/xpm-next/fix-campaign/sequence.tsv`.
4. `analyze_fix_sessions.sh OUT SESSION1 SESSION2 SESSION3`, then copy the TeX
   files into `paper/generated/` and update the adapter section.

Never run the E3 `--split-irq` or E4 `--tcp-queue` layouts: both froze amma.
