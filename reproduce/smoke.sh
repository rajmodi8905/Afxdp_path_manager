#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
python=${PYTHON:-python3}
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT

"$python" -B -m unittest discover -s "$here/analysis" -p 'test_*.py'
for driver in run_e1 run_e2 run_followup run_c1 run_e6_resume run_redirect_replay run_revision_checks; do
    "$python" -B "$here/campaign/$driver.py" --help >/dev/null
done
for script in "$here"/campaign/*.sh "$here/regenerate.sh"; do
    bash -n "$script"
done
"$python" -B "$here/campaign/emit_e1_tex.py" \
    --e1 "$here/example-coexistence" --out "$scratch/coexistence.tex"
grep -Fq 'res@e1-tcp-F-median\endcsname{42.19}' "$scratch/coexistence.tex"
"$python" -B "$here/campaign/emit_redirect_replay_tex.py" \
    --points "$here/inputs/redirect-replay-points.csv" --out "$scratch/redirect-replay.tex"
cmp "$scratch/redirect-replay.tex" "$here/../paper/generated/redirect-replay.tex"
"$python" -B "$here/campaign/emit_revision_tex.py" \
    --inputs "$here/inputs" --out "$scratch/revision.tex"
cmp "$scratch/revision.tex" "$here/../paper/generated/revision.tex"
"$python" -B "$here/campaign/emit_compact_review_tex.py" --points "$here/inputs/compact-review-points.csv" --out "$scratch/compact-review.tex"
cmp "$scratch/compact-review.tex" "$here/../paper/generated/compact-review.tex"
"$python" -B "$here/campaign/emit_hardware_reference_tex.py" --points "$here/inputs/hardware-reference-points.csv" --accounting "$here/inputs/reference-collector-accounting.csv" \
    --stalled "$here/inputs/hardware-reference-stalled.csv" --out "$scratch/hardware-reference.tex"
cmp "$scratch/hardware-reference.tex" "$here/../paper/generated/hardware-reference.tex"
"$python" -B "$here/campaign/confirmation_trials.py" --out "$here/inputs/confirmation-trials.csv" --tex "$scratch/confirmation-trials.tex"
"$python" -B "$here/campaign/adapter_sessions.py" --points "$here/inputs/adapter-session-trials.csv" \
    --latest "$here/inputs/confirmation-trials.csv" --december28 "$here/inputs/december28-trials.csv" \
    --replay "$here/inputs/redirect-replay-points.csv" --out "$scratch/adapter-sessions.tex"
"$python" -B "$here/campaign/score_irq_predictions.py" --original "$here/inputs/irq-model-registration.json" \
    --compact "$here/inputs/irq-model-compact-registration.json" --trials "$here/inputs/confirmation-trials.csv" \
    --archive "$here/inputs/adapter-session-trials.csv" --classifier-archive "$here/inputs/benchmark-update-values.csv" \
    --csv "$scratch/irq-model-scores.csv" --out "$scratch/irq-model-scores.tex"
"$python" -B "$here/campaign/score_egress_inline.py" --trials "$here/inputs/egress-inline-trials.csv" \
    --tex "$scratch/egress-inline.tex" >/dev/null
"$python" -B "$here/campaign/copy_path_model.py" --trials "$here/inputs/confirmation-trials.csv" \
    --inline "$here/inputs/egress-inline-trials.csv" \
    --references "$here/inputs/hardware-reference-points.csv" \
    --single-kind "$here/inputs/review3-reference-trials.csv" \
    --points "$here/inputs/compact-review-points.csv" --ingress "$here/inputs/ingress-figure.csv" --tex "$scratch/copy-path-model.tex" >/dev/null
"$python" -B "$here/campaign/emit_review3_tex.py" --trials "$here/inputs/review3-reference-trials.csv" --out "$scratch/review3.tex"
"$python" -B "$here/campaign/emit_comparison_checks_tex.py" --trials "$here/inputs/confirmation-trials.csv" \
    --points "$here/inputs/compact-review-points.csv" --earlier "$here/inputs/benchmark-update-values.csv" \
    --references "$here/inputs/review3-reference-trials.csv" --inline "$here/inputs/egress-inline-trials.csv" \
    --sessions "$here/inputs/adapter-session-trials.csv" \
    --recovery "$here/inputs/revision-recovery.csv" --out "$scratch/comparison-checks.tex"
"$python" -B "$here/campaign/emit_copy_state_tex.py" --trials "$here/inputs/december28-copy-states.csv" \
    --series "$here/inputs/december28-copy-series.csv" --descriptors "$here/inputs/december29-descriptor-sizes.csv" \
    --tested "$here/inputs/december29-descriptor-blocks.csv" --packing "$here/inputs/december30-packing-counts.csv" --out "$scratch/copy-states.tex"
"$python" -B "$here/campaign/emit_december28_tex.py" --trials "$here/inputs/december28-trials.csv" \
    --earlier "$here/inputs/review3-reference-trials.csv" --out "$scratch/december28.tex"
"$python" -B "$here/campaign/emit_matched_crash_tex.py" --trials "$here/inputs/december29-matched-crash.json" --polling "$here/inputs/december30-crash-polling.json" --out "$scratch/matched-crash.tex"
for table in confirmation-trials adapter-sessions irq-model-scores egress-inline copy-path-model review3 comparison-checks copy-states december28 matched-crash; do
    cmp "$scratch/$table.tex" "$here/../paper/generated/$table.tex"
done
cmp "$scratch/irq-model-scores.csv" "$here/inputs/irq-model-scores.csv"
"$python" -B "$here/campaign/test_cross_session_e2.py"
"$python" -B "$here/campaign/test_crash_retry.py"
"$python" -B "$here/campaign/test_emit_matched_crash.py"
for test in score_copy_states score_descriptor_sizes score_nf_cost adapter_crash emit_december28 repeat_trials; do
    "$python" -B "$here/campaign/test_$test.py"
done
echo "Reproducibility smoke checks passed."
