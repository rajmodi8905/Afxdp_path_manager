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
"$python" -B "$here/campaign/emit_hardware_reference_tex.py" --points "$here/inputs/hardware-reference-points.csv" --out "$scratch/hardware-reference.tex"
cmp "$scratch/hardware-reference.tex" "$here/../paper/generated/hardware-reference.tex"
"$python" -B "$here/campaign/test_cross_session_e2.py"
echo "Reproducibility smoke checks passed."
