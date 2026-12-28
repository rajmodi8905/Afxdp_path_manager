#!/usr/bin/env bash
# Rebuild paper table inputs and analysis figures from the supplied evidence.
set -euo pipefail
if [[ $# != 5 ]]; then
    echo "Usage: $0 HISTORICAL_RESULTS WORKSPACE WORKSTREAMS CAMPAIGN OUTPUT" >&2
    exit 64
fi
here=$(cd "$(dirname "$0")" && pwd)
historical=$1
workspace=$2
workstreams=$3
campaign=$4
output=$5
python=${PYTHON:-python3}
mkdir -p "$output"
bash "$here/analysis/regenerate.sh" "$historical" "$output"
"$python" -B "$here/analysis/followup_results.py" --workspace "$workspace" \
    --workstreams "$workstreams" --output "$output"
adapter_results="$workstreams/p4-onvm-native-adapter/bench/results"
"$python" -B "$here/campaign/audit_p4_selected.py" \
    --redirect "$adapter_results/p4-redirect/main" --adapters "$adapter_results/p4-adapter-run/main" \
    --output "$output/adapter-confirmations.csv"
"$python" -B "$here/campaign/emit_e1_tex.py" --e1 "$campaign/e1" --out "$output/coexistence.tex"
"$python" -B "$here/campaign/emit_redirect_replay_tex.py" \
    --points "${XPM_REDIRECT_REPLAY_CSV:-$here/inputs/redirect-replay-points.csv}" \
    --out "$output/redirect-replay.tex"
"$python" -B "$here/analysis/remaining_results.py" --campaign "$campaign" --output "$output" --e6
if [[ -n ${XPM_REVISION_RUNS:-} ]]; then
    "$python" -B "$here/campaign/emit_revision_tex.py" --raw "$XPM_REVISION_RUNS" \
        --inputs "$output/revision-inputs" --out "$output/revision.tex"
else
    "$python" -B "$here/campaign/emit_revision_tex.py" \
        --inputs "$here/inputs" --out "$output/revision.tex"
fi
if [[ -n ${XPM_COMPACT_RUNS:-} ]]; then
    "$python" -B "$here/campaign/emit_compact_review_tex.py" --capture "$XPM_COMPACT_RUNS" \
        --points "$output/compact-review-points.csv" --out "$output/compact-review.tex"
else
    "$python" -B "$here/campaign/emit_compact_review_tex.py" \
        --points "$here/inputs/compact-review-points.csv" --out "$output/compact-review.tex"
fi
if [[ -n ${XPM_REFERENCE_RUNS:-} ]]; then
    "$python" -B "$here/campaign/emit_hardware_reference_tex.py" --references "$XPM_REFERENCE_RUNS" \
        --points "$output/hardware-reference-points.csv" --accounting "$output/reference-collector-accounting.csv" \
        --stalled "$here/inputs/hardware-reference-stalled.csv" \
        --out "$output/hardware-reference.tex"
else
    "$python" -B "$here/campaign/emit_hardware_reference_tex.py" \
        --points "$here/inputs/hardware-reference-points.csv" \
        --accounting "$here/inputs/reference-collector-accounting.csv" \
        --stalled "$here/inputs/hardware-reference-stalled.csv" --out "$output/hardware-reference.tex"
fi
if [[ -n ${XPM_COMPACT_RUNS:-} && -n ${XPM_REFERENCE_RUNS:-} ]]; then
    "$python" -B "$here/campaign/summarize_priority.py" --primary "$XPM_COMPACT_RUNS" \
        --references "$XPM_REFERENCE_RUNS" --output "$output"
fi
trials="$here/inputs/confirmation-trials.csv"
if [[ -n ${XPM_COMPACT_RUNS:-} ]]; then
    trials="$output/confirmation-trials.csv"
    "$python" -B "$here/campaign/confirmation_trials.py" --capture "$XPM_COMPACT_RUNS" \
        --out "$trials" --tex "$output/confirmation-trials.tex"
else
    "$python" -B "$here/campaign/confirmation_trials.py" --out "$trials" --tex "$output/confirmation-trials.tex"
fi
"$python" -B "$here/campaign/adapter_sessions.py" --first-adapters "$adapter_results/p4-adapter-run/main" \
    --first-redirect "$adapter_results/p4-redirect/main" --second "$adapter_results/sigmetrics27-e2-20261219T121210Z" \
    --points "$output/adapter-session-trials.csv" --latest "$trials" \
    --replay "${XPM_REDIRECT_REPLAY_CSV:-$here/inputs/redirect-replay-points.csv}" --out "$output/adapter-sessions.tex"
"$python" -B "$here/campaign/score_irq_predictions.py" --original "$here/inputs/irq-model-registration.json" \
    --compact "$here/inputs/irq-model-compact-registration.json" --trials "$trials" \
    --archive "$output/adapter-session-trials.csv" --classifier-archive "$here/inputs/benchmark-update-values.csv" \
    --csv "$output/irq-model-scores.csv" --out "$output/irq-model-scores.tex"
"$python" -B "$here/campaign/score_egress_inline.py" --trials "$here/inputs/egress-inline-trials.csv" \
    --tex "$output/egress-inline.tex"
"$python" -B "$here/campaign/copy_path_model.py" --trials "$trials" \
    --inline "$here/inputs/egress-inline-trials.csv" \
    --references "$here/inputs/hardware-reference-points.csv" \
    --single-kind "$here/inputs/review3-reference-trials.csv" \
    --points "$here/inputs/compact-review-points.csv" --ingress "$here/inputs/ingress-figure.csv" --tex "$output/copy-path-model.tex" \
    --figure "$output/xpm-copy-path.pdf"
"$python" -B "$here/campaign/emit_review3_tex.py" --trials "$here/inputs/review3-reference-trials.csv" \
    --out "$output/review3.tex"
"$python" -B "$here/campaign/emit_comparison_checks_tex.py" --trials "$trials" \
    --points "$here/inputs/compact-review-points.csv" --earlier "$here/inputs/benchmark-update-values.csv" \
    --references "$here/inputs/review3-reference-trials.csv" --inline "$here/inputs/egress-inline-trials.csv" \
    --sessions "$here/inputs/adapter-session-trials.csv" --recovery "$here/inputs/revision-recovery.csv" \
    --out "$output/comparison-checks.tex"
# This replaces the loss plot written by summarize_priority.py.
"$python" -B "$here/campaign/plot_adapter_loss.py" --trials "$trials" --out "$output/xpm-adapter-loss-curves.pdf"
"$python" -B "$here/analysis/plot_ingress.py" "$here/inputs/ingress-figure.csv" \
    "$output/xpm-ingress-loss.pdf" "$output/xpm-ingress-loss.tex"
"$python" -B "$here/figures/src/make_packet_journey.py" "$output/xpm-packet-journey.pdf"
"$python" -B "$here/figures/src/make_diagrams.py" "$output"
