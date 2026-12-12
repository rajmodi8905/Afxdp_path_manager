# PR #1 end-to-end hardware review tooling (11–12 December 2026)

This is the reviewer's own tooling and notes from the end-to-end hardware review
of [PR #1](https://github.com/rajmodi8905/Afxdp_path_manager/pull/1). It is kept
apart from the PR so it doesn't mix with project code. Results and project
fixes from this work are on the PR branches:

- `final-manager-release` (PR #1) `6da03d5`: completed chain-length (22/22) and
  copy-attribution (24/24) results, plus `docs/e2e-review-2026-12-12.md`.
- `review-matched-baselines` `fb4396b`, `9eee956`: stock-ONVM AF_XDP baseline
  adapter fixes (offload masking; page-aligned 4 KiB packet pool).

## Contents

| Path | What it is |
|---|---|
| `e2e-review-plan.md` | The review plan written before any hardware access |
| `reviews/` | The two posted PR reviews (hardware review 6295316820, end-to-end review 6302898227) |
| `privileges/` | The least-privilege sudo wrapper the user reviewed: root-owned bundle, argument allow-lists, 6-hour `NOTAFTER` plus a persistent revoke timer, fail-closed setup. `README.md` explains every root command. The container-test Dockerfile is under `container-test/`. |
| `scripts/drive.py`, `jobs-*.txt` | Ran wrapper points from job files (route checks, spot re-runs, F1 diagnosis, NF kills) |
| `scripts/macprobe.sh`, `probedbg.sh`, `scan.py`, `chainshare.py`, `corr.py`, `nic*.py`, `agg.py` | F1 diagnosis: DUT TX MAC sampling, generator vport/phy acceptance share per point and chain case |
| `scripts/chains-start.sh`, `arm-stages.sh`, `stage2_tail.py`, `restart3.sh`, `restart4*.sh`, `perf-owner.sh`, `watch34.sh`, `wait*.sh` | Continued Harsh's campaign from the handover: chain resume, stage-2 tail, stage-3/4 drivers, the perf.data ownership workaround, watchers |
| `scripts/dbg/` | Stage-4 stall diagnosis: testpmd and stock-ONVM reproducers, uprobes on the PMD, ftrace of NAPI/poll, kprobes on `xp_alloc_batch` (fill-queue invalid descriptors and DMA-page contiguity), and a gdb dump of the ONVM pool |

The scripts assume amma's paths (`/home/raj.modi/...`), its NIC names and an
explicit grant of root access. None of them contains a credential.
