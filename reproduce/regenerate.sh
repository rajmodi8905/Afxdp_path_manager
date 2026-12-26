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
        --points "$output/hardware-reference-points.csv" --out "$output/hardware-reference.tex"
else
    "$python" -B "$here/campaign/emit_hardware_reference_tex.py" \
        --points "$here/inputs/hardware-reference-points.csv" --out "$output/hardware-reference.tex"
fi
if [[ -n ${XPM_COMPACT_RUNS:-} && -n ${XPM_REFERENCE_RUNS:-} ]]; then
    "$python" -B "$here/campaign/summarize_priority.py" --primary "$XPM_COMPACT_RUNS" \
        --references "$XPM_REFERENCE_RUNS" --output "$output"
fi
"$python" -B "$here/analysis/plot_ingress.py" "$here/inputs/ingress-figure.csv" \
    "$output/xpm-ingress-loss.pdf" "$output/xpm-ingress-loss.tex"
"$python" -B "$here/figures/src/make_packet_journey.py" "$output/xpm-packet-journey.pdf"
"$python" -B "$here/figures/src/make_diagrams.py" "$output"
