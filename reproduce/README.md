# Reproduce the XPM evaluation

This directory contains the campaign entry points, audits, paper table exporters, registered model inputs, and figure generators. The [runtime setup](../docs/reproducing.md) and [evaluation overview](../docs/evaluation.md) describe the build and the metric definitions.

## Check the public checkout

```sh
bash reproduce/smoke.sh
```

The smoke test runs the offline analysis unit tests, checks `--help` for seven acquisition drivers, and syntax-checks the campaign shell scripts. It verifies one TCP coexistence value and regenerates the redirect replay table from the bundled inputs. It also checks the revision, compact review and hardware-reference table exporters against the manuscript, and exercises the cross-session statistical routines. `inputs/benchmark-update-values.csv` records the published values for the follow-up evaluation. The ingress figure and the AES overload summary have compact input tables under `inputs/`.

## Regenerate tables and figures

Install the plotting dependencies in a virtual environment using [the analysis requirements](../bench/review/requirements-analysis.txt). The historical input tree is [archived at commit 6dbdf3b5](https://github.com/rajmodi8905/Afxdp_path_manager/tree/6dbdf3b587231445c0c00a5a56b5169ff7ce819d/results/paper-evaluation/results-paper). For the later sessions, use the acquisition evidence bundle containing the original run JSON, manifests, and counters. Raw measurements and built binaries are separate inputs to the exporters. The code repository contains the scripts and compact derived tables. The fixed-rate redirect replay exporter uses the bundled `inputs/redirect-replay-points.csv`. Set `XPM_REDIRECT_REPLAY_CSV` to export the medians from a fresh replay.

```sh
PYTHON=python3 bash reproduce/regenerate.sh \
  HISTORICAL_RESULTS_PAPER WORKSPACE WORKSTREAMS LATEST_CAMPAIGN OUTPUT
```

- `HISTORICAL_RESULTS_PAPER` contains `paper-final-r3-20261212/` and `paper-followups-20261214/`.
- `WORKSPACE` contains `bench/results/p5-deployment/` and the earlier profiling results under `bench/.build/sigmetrics2027-p0-resume/bench/results/p0-resume/`.
- `WORKSTREAMS` contains `p4-onvm-native-adapter/bench/results/`, including the matched adapter trials and recheck.
- `LATEST_CAMPAIGN` contains `e1/`, `e2/`, `e3/`, `e4/`, `c1/`, `e5/`, `e6/`, and `m1/`. Preserve the session pointers and each session's `runs.json`, `manifest.json` and point records.

If the bundle was relocated, set `XPM_PATH_MAP` to an untracked JSON file mapping each original absolute path prefix to its new absolute prefix. Use the prefixes from the acquisition manifests. The exporters check hashes against the original record bytes. The provenance files emitted by the exporters identify the runs used. The model plot is generated from the same audited PDR confirmations as its numeric results. To produce PDF versions of the diagrams, run `reproduce/figures/src/make_diagrams.py OUTPUT --pdf` with Chromium or Chrome available. Set `CHROME_BIN` to choose the executable.

## Find the evidence for a result

Dates below are UTC. The short hexadecimal values are SHA-256 prefixes of the measured manager binaries unless marked as source revisions. The full hashes and the generator, NF, and XDP hashes are in the acquisition manifests.

| Paper result | Campaign or input | Build identity |
| --- | --- | --- |
| Historical KNI and FLASH references, chain-length figure | `paper-final-r3-20261212/01-loss-load` and `02-chain-length`, 12–13 Dec | XPM `9dfe0d3d0627`. FLASH source `5bb8c14`. |
| Same-build crossing rates and CPU cost | Follow-up `e1-copy-crossing`, `e1z-zero-crossing`, and `e1c`; deployment `e5-1518`; campaign E5 | Follow-up `b2b8ae29de6a`, deployment 1518 B `7439d55cca99`, E5 forwarding `1620eff28310`, E5 residence profiling `199563ac10fc`. |
| Adapter sessions before 25 December and redirect replay | Adapters `p4-adapter-run/main` (17 Dec), redirect-only XPM `p4-redirect/main` (18 Dec), interleaved session `sigmetrics27-e2-20261219T121210Z`, and `redirect-replay-20261220T143357Z`. Trials in [adapter-session-trials.csv](inputs/adapter-session-trials.csv) and [redirect-replay-points.csv](inputs/redirect-replay-points.csv). | XPM `b205c83a5b6d` on 19 Dec. Repaired ONVM adapter `09620c727b4d`. Linux `6.8.0-149-generic`. |
| Standard MTU in both directions | `p5-deployment/a2o` and `o2a-1518`, 16 Dec | `4fadcc507ec0`. |
| Independent chains and TCP coexistence tables | E4 `20261219T193104Z` and E1 `E1-20261219T115341Z` | E4 `1620eff28310`. E1 source revision in manifest `f00c97c9`. |
| Scan, encrypt, and monitor tables | E6 `20261220T055110Z-matched` | `1620eff28310`. |
| Native capacity model and induced-work plot | Follow-up `e3-demand` and `e3-spin-*` starting 14 Dec, plus M1 `20261219T224441Z` | Demand profiling `07751a0a2125`. Induced work and M1 `b2b8ae29de6a`. |
| Ingress figure and IRQ intervention table | [Ingress figure input](inputs/ingress-figure.csv), E3 `20261219T171826Z` | E3 forwarding `1620eff28310` and ingress instrumentation `199563ac10fc`. The [profiling patch](inputs/ingress-manager.patch) identifies the earlier profiling source. |
| NF failure and recovery table | C1 `20261219T201627Z` and follow-up `e6r2-nfkill` | C1 `b205c83a5b6d`. Earlier timing source revision `43ab24b`. |
| Revised build recovery and forwarding | `pr3-review-20261224-final-regression/c1` and `regression`, 24 Dec | Measured XPM source `99941851`, manager `6aade1976fa0`, old ONVM-only `43ab24b`, old mixed `09527f66`. |
| NEXT hardware qualification | `revision-priority/next-check/next`, 25 Dec | Measured XPM source `b5671b3`. Point and ownership audit digests are in [the compact records](inputs/next-qualification.csv). |
| Revised adapter, one-NF, copy/transfer and five held-out model settings | `revision-priority/e2-session-1`, `matched-session-1`, `copy-transfer`, and `irq-model-compact`, 25–26 Dec | XPM source `b5671b3`, Linux `6.8.0-149-generic`; Audited point hashes and derived measurements in [compact-review-points.csv](inputs/compact-review-points.csv). Every survey and confirmation trial, including failed groups, is in [confirmation-trials.csv](inputs/confirmation-trials.csv). |
| Registered IRQ-model predictions and scores | [First eight](inputs/irq-model-registration.json) and [last five](inputs/irq-model-compact-registration.json) registrations, scored in [irq-model-scores.csv](inputs/irq-model-scores.csv) | Measured rates from the 25 Dec row above. |
| Single-queue forwarding references | `revision-priority-references/session-1-*`, 25–26 Dec | Reference harness revisions `39715b1`, `fdf2c54`, `d8a5215`, `7538d10`; DPDK 20.05 mlx5 `85867ae45f6f`, Linux v5.15 `xdpsock` `6e51d5f24038`, DPDK 24.11.0 AF_XDP `8438df5c7ca5`. Linux `6.8.0-149-generic`. See [hardware-reference-points.csv](inputs/hardware-reference-points.csv) for full hashes and qualification status. [reference-collector-accounting.csv](inputs/reference-collector-accounting.csv) compares the frames that reached the generator with the frames its collector counted. |

Campaigns through 16 December ran on Linux `6.8.0-138-generic`. All later campaigns, including the revision measurements, ran on `6.8.0-149-generic`. Per-trial source revisions, binary hashes, evidence hashes and run identifiers are recorded in `inputs/revision-forwarding.csv` and `inputs/revision-recovery.csv`.

The pinned historical commits are also available under the tags `sigmetrics2027-historical-results`, `sigmetrics2027-xdp-program-selection`, `sigmetrics2027-redirect-campaign`, and `sigmetrics2027-deferred-drop`. The later command-line validation and validation-build ownership checks are release changes; the 25 December hardware campaign remains pinned to `b5671b3`.

E1, E3–E6, C1, and M1 record Linux `6.8.0-149-generic` in their session manifests. Keep the historical and deployment cohorts separate when summarizing the records.

## Acquire new measurements

Use an isolated testbed with dedicated test links and the CPU, queue, and NUMA placements in the supplied host profiles. Build the pinned manager and benchmark dependencies before running the campaign. The runners use advisory hardware locks, restore NIC settings after a point, and require a fresh directory for an acquisition. Set `XPM_HARNESS` and `XPM_ADAPTER_HARNESS` to the trusted build checkouts. The original adapter harness is [b2712489](https://github.com/rajmodi8905/Afxdp_path_manager/tree/b2712489ae321a6c68e1972a55e2dd13fbf3cd14), and the original XPM harness is [09527f66](https://github.com/rajmodi8905/Afxdp_path_manager/tree/09527f663d5ea9bbfc8446d819c5bae560e1dad3). The current checkout includes the IPv4/UDP copy-audit fix required for E6. The [adapter build guide](../bench/baselines/onvm_af_xdp/README.md) links the complete PMD TX patches and the separate initialization adapter.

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

## Revision measurements (24 December)

Recreate the published fixed-rate forwarding and fail-stop results from the
compact inputs:

```sh
python3 -B reproduce/campaign/emit_revision_tex.py \
  --inputs reproduce/inputs --out revision.tex
```

With the original revision campaign directory (containing `c1/` and
`regression/`), add `--raw DIR` and use an empty output directory for
`--inputs`. The exporter verifies point hashes, matching records, receiver
and restoration audits, and all twenty frame-accounting audits. The
full regeneration command also accepts `XPM_REVISION_RUNS=DIR` to regenerate
from raw results.

To acquire the regression again, use the measured XPM revision
`99941851cdab5c6653f6be50ebe61cbfcaebe633` and the original frozen input
binaries. Set `XPM_HARNESS`, `XPM_RESULTS` and `XPM_ADAPTER_INPUTS` as above.
Use the harness's benchmark results root for `XPM_RESULTS`; link the
archived `p5-deployment` and `zero-copy-manager-20261202` inputs there if
needed. Use a fresh directory under that root for `XPM_CAMPAIGN`.

```sh
python3 -B reproduce/campaign/run_c1.py --output "$XPM_CAMPAIGN/c1-pilot" --pilot
python3 -B reproduce/campaign/run_c1.py --output "$XPM_CAMPAIGN/c1"
python3 -B reproduce/campaign/run_revision_checks.py \
  --output "$XPM_CAMPAIGN/regression" \
  --old-onvm-inputs "$OLD_ONVM_INPUTS" --old-onvm-root "$OLD_ONVM_ROOT" \
  --old-mixed-inputs "$OLD_MIXED_INPUTS" --old-mixed-root "$OLD_MIXED_ROOT"
```

`OLD_ONVM_INPUTS` is the `paper-followups-20261214/e2-xpm-fixed/inputs`
archive and `OLD_MIXED_INPUTS` is `p4-redirect/main/inputs` from the adapter
workstream. Set the corresponding roots to the executable roots embedded
in those archived manager binaries, with the original rebuilt NFs. When
the old ONVM root's Git metadata is missing, supply a verified checkout
of `43ab24b` with the same NF binaries via `--old-onvm-source`.
The NEXT-only test (`--next-only`) passed five trials on 25 December after the default-chain flow-table lookup was corrected. The compact [qualification records](inputs/next-qualification.csv) contain point and frame-audit hashes. The revised adapter placement also passed low-load qualification for both adapter layouts and both XPM XDP programs. Full same-session throughput confirmations are a separate campaign.

A rejected collector interval is censored and retried under the same measurement policy. For an existing frozen acquisition stopped solely by this timing audit, run `XPM_HARNESS=FROZEN_CHECKOUT python3 campaign/resume_e2.py --recover-collector-window --session N --output SESSION_DIR` with the original acquisition environment. The wrapper verifies host restoration and preserves the rejected record before resuming the trial.

For an interleaved E2 campaign, `run_e2.py --session N`
sets the randomized session order. Use
`analyze_fix_sessions.sh OUTPUT SESSION1 SESSION2 SESSION3` for the
session-level estimates and equivalence tests after the sessions complete. `campaign/summarize_priority.py --primary DIR --references DIR --output DIR` aggregates confirmed single-queue groups, including one-NF and forwarding-reference sessions, and plots the adapter loss curves. `campaign/run_additional.py` runs interleaved one-NF stock-ONVM and XPM comparisons or paired copy/transfer confirmations. `campaign/build_hardware_references.sh` and `campaign/run_hardware_reference.py` acquire independent single-queue `testpmd` I/O, Linux v5.15 `xdpsock` L2 forwarding, and DPDK v24.11 AF_XDP I/O references (one queue per port, shared UMEM, busy-poll budget 32). Each reference requires its own low-load qualification before capacity measurements. After an interrupted reference, `run_hardware_reference.py --sizes B ... --qualification-sizes B ... --seed-pps N` measures only the outstanding sizes. A verified shutdown rejection is censored; existing confirmed sizes remain in the original evidence directory. The mlx5 I/O reference forwards between its two physical ports with unchanged Ethernet addresses; the MAC-swap hairpin is a separately labelled fallback. The modern MAC-swap reference uses the same two AF_XDP sockets, shared UMEM and busy-poll budget with rewritten Ethernet headers. The fixed-rate option `--fixed-rate-pps` permits an outstanding condition to be confirmed with only one group of five trials. Testpmd is stopped using its interactive quit command. The AF_XDP references verify actual socket zero-copy mode independently of XPM frame ownership. The modern PMD also records both socket binds and the shared-UMEM flag with a setup-only audit library built using `build_hardware_references.sh socket-audit SDK BUILD_ROOT` and selected by `BENCH_XDP_SOCKET_AUDIT_LIB`.

The forwarding-reference table uses `campaign/emit_hardware_reference_tex.py --points inputs/hardware-reference-points.csv --accounting inputs/reference-collector-accounting.csv --stalled inputs/hardware-reference-stalled.csv --out ../paper/generated/hardware-reference.tex`. Supply `--references RAW_REFERENCE_TREE` to rebuild both CSV files from the original audited points, including the socket evidence and binary digests. `XPM_COMPACT_RUNS` and `XPM_REFERENCE_RUNS` select the original raw acquisitions in `regenerate.sh`; the bundled compact inputs regenerate the manuscript macros independently.

Do not use the `modern_afxdp_io` results as forwarding capacity. That mode returns frames with unchanged MAC addresses, and above 100 kpps the collector counted only 17-27% of the frames that arrived at the generator. The paper omits it. The MAC-swap modes do not have this problem. `inputs/hardware-reference-stalled.csv` lists 128 reference runs from 26 December that are invalid as measurements of the forwarder: a kernel USB power-management loop held about 96% of the CPU of one generator thread. They stay in the points file, and `--stalled` excludes them. They cover every modern MAC-swap run, the first 128-byte `xdpsock` search and the 1024-byte mlx5 runs. `inputs/review3-reference-trials.csv` holds the repeats on a quiet host, with the modern PMD both with and without busy polling, and `campaign/emit_review3_tex.py` generates their macros. `campaign/audit_generator_cpus.py` finds such runs in raw data.

These scripts regenerate the manuscript values for the confirmation rule, the adapter sessions, the model scores, the driver copy path, the experiments of 28 and 29 December, and the figures from the bundled inputs:

```sh
cd reproduce
python3 campaign/confirmation_trials.py --out inputs/confirmation-trials.csv --tex ../paper/generated/confirmation-trials.tex
python3 campaign/adapter_sessions.py --points inputs/adapter-session-trials.csv \
  --latest inputs/confirmation-trials.csv --replay inputs/redirect-replay-points.csv \
  --december28 inputs/december28-trials.csv --out ../paper/generated/adapter-sessions.tex
python3 campaign/score_irq_predictions.py --original inputs/irq-model-registration.json \
  --compact inputs/irq-model-compact-registration.json --trials inputs/confirmation-trials.csv \
  --archive inputs/adapter-session-trials.csv --classifier-archive inputs/benchmark-update-values.csv \
  --csv inputs/irq-model-scores.csv --out ../paper/generated/irq-model-scores.tex
python3 campaign/score_egress_inline.py --trials inputs/egress-inline-trials.csv \
  --tex ../paper/generated/egress-inline.tex
python3 campaign/copy_path_model.py --trials inputs/confirmation-trials.csv \
  --inline inputs/egress-inline-trials.csv --references inputs/hardware-reference-points.csv \
  --single-kind inputs/review3-reference-trials.csv --points inputs/compact-review-points.csv \
  --ingress inputs/ingress-figure.csv --tex ../paper/generated/copy-path-model.tex \
  --copy-states inputs/december28-copy-states.csv \
  --descriptors inputs/december29-descriptor-sizes.csv inputs/december29-descriptor-blocks.csv \
  --figure ../paper/figures/xpm-copy-path.pdf
python3 campaign/plot_adapter_loss.py --trials inputs/confirmation-trials.csv \
  --out ../paper/figures/xpm-adapter-loss-curves.pdf
python3 campaign/emit_december28_tex.py --trials inputs/december28-trials.csv \
  --earlier inputs/review3-reference-trials.csv --out ../paper/generated/december28.tex
python3 campaign/emit_matched_crash_tex.py --trials inputs/december29-matched-crash.json --out ../paper/generated/matched-crash.tex
python3 campaign/emit_copy_state_tex.py --trials inputs/december28-copy-states.csv \
  --series inputs/december28-copy-series.csv --descriptors inputs/december29-descriptor-sizes.csv \
  --tested inputs/december29-descriptor-blocks.csv --out ../paper/generated/copy-states.tex
```

To rebuild the trial tables from raw records, add `--capture RAW_CAMPAIGN` to the first command, and `--first-adapters`, `--first-redirect` and `--second` with the three earlier raw campaigns to the second.

The completed compact measurements can regenerate their manuscript macros with `python3 campaign/emit_compact_review_tex.py --points inputs/compact-review-points.csv --out ../paper/generated/compact-review.tex`. Add `--capture RAW_CAMPAIGN` to rebuild the compact CSV and verify the original point evidence hashes. The figures are produced by `campaign/summarize_priority.py`.

The deadline-bounded campaign uses `campaign/compact-e2.py` to finish the outstanding E2 frame size in the original session. `campaign/run_additional.py` and `campaign/run_hardware_reference.py` use a bounded survey of at most five new offered rates, no more than five long trials at each candidate rate, and at most three distinct confirmation rates. The [single-queue summary](inputs/single-queue-summary.csv) records the 43 confirmed groups across the revised adapter, one-NF, copy/transfer and independent reference acquisitions, including 95% bootstrap intervals over the passing trials of each group. Those intervals do not include the failed groups or the variation between sessions, so the paper does not use them. It is generated by `campaign/summarize_priority.py` using the two raw acquisition roots. The analysis reports one-session uncertainty when only one session was acquired; it does not estimate independent-session variance in that case.

The [five new held-out predictions](inputs/irq-model-compact-registration.json) replace the planned additional daily E2 acquisitions for model validation. They use interpolation of the archived IRQ demands at previously unmeasured 192-, 384-, and 768-byte settings. `campaign/compact-model.py register` fixes the predicted rates before acquisition; `measure` tests them with the same shared-IRQ single-queue profile. The original [eight predictions](inputs/irq-model-registration.json) remain the record of the earlier planned multi-session study.

The [registered IRQ-model predictions](inputs/irq-model-registration.json) use archived survey-stage CPU tick counters and are fixed before sessions 2 and 3. `campaign/irq_model.py fit` regenerates the predictions from the archived E3 and E2 campaigns; `evaluate` consumes the two later complete E2 sessions and generates a prediction-versus-measurement plot.

The `summarize_*.py` and `audit_*.py` scripts consume completed sessions without driving traffic. `audit_p4_selected.py` separately verifies the PDR confirmations for the historical redirect and direct-adapter comparison. Use the artifact's recorded configurations to preserve different CPU placements, policy settings and binaries across cohorts.
