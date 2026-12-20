# Reproduce the XPM evaluation

This directory contains the campaign entry points, audits, paper table exporters, registered model inputs, and figure generators. The [runtime setup](../docs/reproducing.md) and [evaluation overview](../docs/evaluation.md) describe the build and the metric definitions.

## Check the public checkout

```sh
bash reproduce/smoke.sh
```

The smoke test checks the offline exporters, loads the acquisition entry points, and recreates the TCP coexistence table inputs from the bundled summary. `inputs/benchmark-update-values.csv` records the published values for the follow-up evaluation. The ingress figure and the AES overload summary have compact input tables under `inputs/`.

## Regenerate tables and figures

Install the plotting dependencies in a virtual environment using [the analysis requirements](../bench/review/requirements-analysis.txt). The historical input tree is [archived at commit 6dbdf3b5](https://github.com/rajmodi8905/Afxdp_path_manager/tree/6dbdf3b587231445c0c00a5a56b5169ff7ce819d/results/paper-evaluation/results-paper). For the later sessions, use the acquisition evidence bundle containing the original run JSON, manifests, and counters. Raw measurements and built binaries are separate inputs to the exporters. The code repository contains the scripts and compact derived tables. The fixed-rate redirect replay medians uses the bundled `inputs/redirect-replay-points.csv`. Set `XPM_REDIRECT_REPLAY_CSV` to export the medians from a fresh replay.

```sh
PYTHON=python3 bash reproduce/regenerate.sh \
  HISTORICAL_RESULTS_PAPER WORKSPACE WORKSTREAMS LATEST_CAMPAIGN OUTPUT
```

- `HISTORICAL_RESULTS_PAPER` contains `paper-final-r3-20261212/` and `paper-followups-20261214/`.
- `WORKSPACE` contains `bench/results/p5-deployment/` and the earlier profiling results under `bench/.build/sigmetrics2027-p0-resume/bench/results/p0-resume/`.
- `WORKSTREAMS` contains `p4-onvm-native-adapter/bench/results/`, including the matched adapter trials and recheck.
- `LATEST_CAMPAIGN` contains `e1/`, `e2/`, `e3/`, `e4/`, `c1/`, `e5/`, `e6/`, and `m1/`. Preserve the session pointers and each session's `runs.json`, `manifest.json` and point records.

If the bundle was relocated, set `XPM_PATH_MAP` to an untracked JSON file mapping each original absolute path prefix to its new absolute prefix. Use the prefixes from the acquisition manifests. The exporters check hashes against the original record bytes. Each generated provenance file identifies the runs used. To produce PDF versions of the diagrams, run `reproduce/figures/src/make_diagrams.py OUTPUT --pdf` with Chromium or Chrome available. Set `CHROME_BIN` to choose the executable.

## Acquire new measurements

Use an isolated testbed with dedicated test links and the CPU, queue, and NUMA placements in the supplied host profiles. Build the pinned manager and benchmark dependencies before running the campaign. The runners use advisory hardware locks, restore NIC settings after a point, and require a fresh directory for an acquisition. Set `XPM_HARNESS` and `XPM_ADAPTER_HARNESS` to the trusted build checkouts. The original adapter harness is [b2712489](https://github.com/rajmodi8905/Afxdp_path_manager/tree/b2712489ae321a6c68e1972a55e2dd13fbf3cd14), and the original XPM harness is [09527f66](https://github.com/rajmodi8905/Afxdp_path_manager/tree/09527f663d5ea9bbfc8446d819c5bae560e1dad3). The current checkout includes the later IPv4/UDP copy-audit fix required for E6.

The [ingress profiling source patch](inputs/ingress-manager.patch) applies to historical XPM commit `7d48f1c4b668ce6550eca2c4f65bdbb18502f40e`. Build the profiled manager in a separate build directory with `EXTRA_CFLAGS="-fno-strict-aliasing -DAFXDP_PROFILE_INGRESS"`.

`XPM_RESULTS` defaults to `bench/results`. Use it for the prepared trial inputs. Keep the selected XPM checkout's `bench/results` at that path or link it to that path so the transactional runner can validate its output location. `XPM_CAMPAIGN` defaults to `$XPM_RESULTS/sigmetrics2027-remaining`. Preserve the frozen executables, paired and standalone environment files, and input manifests from the artifact bundle for an exact rerun. A rebuild with different binaries creates a new measurement session.

| Campaign | Entrypoint in `reproduce/campaign/` | Inputs and outputs |
| --- | --- | --- |
| Historical audit | `audit_history.py` | Original TCP records and historical harness. |
| TCP coexistence | `qualify_linux_queues.sh`, then `run_e1.py` | Uses `p5-deployment/inputs` with its manifest. Writes the two-queue A–G matrix and restoration evidence. Run `finalize_e1.py --campaign DIR` to generate summaries of a new acquisition. |
| Matched adapter and recheck | `run_e2.py --output DIR` | Uses the repaired DPDK 20.05 adapter. Set `XPM_ADAPTER_INPUTS` for its frozen generator and input manifest. Run `--recheck-from STATUS_JSON` in a separate output session. |
| Fixed-rate redirect replay | `run_redirect_replay.py --output DIR` | Interleaves redirect XPM and the fused adapter at the archived rates. `emit_redirect_replay_tex.py --points DIR/replay-points.csv --out FILE` exports the manuscript values. |
| IRQ and pacing | `build_e3_generators.sh`, then `run_followup.py e3 --output DIR` | Build the generator SDK with mlx5 enabled and set `RTE_SDK` and `XPM_GENERATOR_TARGET`. Set `XPM_INGRESS_HARNESS` to the checkout holding the frozen release and profiling managers. Use `run_e2.py --fine-sweep-from STATUS_JSON --output DIR` for the paired size survey. |
| Independent chains | `run_followup.py e4 --output DIR` | Uses `p5-deployment/inputs-e3split` for the solo and concurrent layouts. |
| Live NF recovery | `run_c1.py --output DIR` | Requires the deferred-drop build and the registered release NF executables. Targets only benchmark-owned processes. For local validation, run `XPM_DROP_ITERS=5000 bash scripts/test_nf_drop_recovery.sh` without NIC traffic. |
| Copy and transfer | `run_followup.py e5 --output DIR` | Uses the paired forwarding profiles and the frozen profiled build for frame residence. |
| Scan, encrypt and monitor | `run_e6_resume.py --output DIR` | Uses the frozen workload managers under `p5-deployment/e5/inputs` and `p5-deployment/e5-1518/inputs`. Runs endpoint qualifications, five matched common-load pairs, and separate PDR confirmations for both handoffs. |
| Held-out capacity model | `run_followup.py m1 --output DIR` | Uses the baseline input snapshot under `paper-followups-20261214/e3-spin-0/inputs` and the registered held-out protocol. |

The `summarize_*.py` and `audit_*.py` scripts consume completed sessions without driving traffic. `audit_p4_selected.py` separately verifies the PDR confirmations for the historical redirect and direct-adapter comparison. Use the artifact's recorded configurations to preserve different CPU placements, policy settings and binaries across cohorts.
