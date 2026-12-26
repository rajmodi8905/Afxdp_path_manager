#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 2 || $# -gt 3 || ( $# -eq 3 && $3 != --no-figures ) ]]; then
    echo "Usage: $0 RESULTS_PAPER OUT_DIR [--no-figures]" >&2
    exit 2
fi

analysis_dir=$(cd "$(dirname "$0")" && pwd)
r3=$1/paper-final-r3-20261212
followups=$1/paper-followups-20261214
out=$2
python=${PYTHON:-python3}
figure_args=("${@:3}")

"$python" -I "$analysis_dir/make_paper_data.py" "$r3" "$out" "${figure_args[@]}" \
    --copy-crossing "$followups/e1-copy-crossing" \
    --zero-crossing "$followups/e1z-zero-crossing" \
    --pmd-fixed "$followups/e2-pmd-fixed" --pmd-stock "$followups/e2-pmd-stock" \
    --xpm-matched "$followups/e2-xpm" \
    --e5-summary "$followups/e5-real-nfs-r2/e5-summary.json" --copy-common "$followups/e1c"
"$python" -I "$analysis_dir/copy_attribution.py" "$followups/c1-copy-attribution" "$out"
model_args=()
if [[ $# == 2 ]]; then
    model_args+=(--plot)
fi
"$python" -I "$analysis_dir/model_test.py" "$followups" "$out" "${model_args[@]}"
"$python" -I "$analysis_dir/nf_failure.py" "$followups/e6r2-nfkill" "$out"
"$python" -I "$analysis_dir/recovery_regression.py" \
    "$followups/e2-xpm" "$followups/e2-xpm-fixed" \
    "$followups/e1z-zero-crossing" "$followups/e1z2-zero-crossing" "$out"
