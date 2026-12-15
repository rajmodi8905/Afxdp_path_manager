#!/usr/bin/env bash
# Regenerate every number and figure in paper/generated/ from the per-run records in this folder.
# Usage: results/paper-evaluation/regenerate-paper-data.sh OUT_DIR   (needs python3 with matplotlib, numpy)
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); REPO=$(cd "$HERE/../.." && pwd)
OUT=${1:?usage: $0 OUT_DIR}; mkdir -p "$OUT"
R3=$HERE/results-paper/paper-final-r3-20261212
FU=$HERE/results-paper/paper-followups-20261214
A=$REPO/paper/analysis
PY=${PYTHON:-python3}
$PY -I $A/make_paper_data.py "$R3" "$OUT" \
  --copy-crossing "$FU/e1-copy-crossing" --zero-crossing "$FU/e1z-zero-crossing" \
  --pmd-fixed "$FU/e2-pmd-fixed" --pmd-stock "$FU/e2-pmd-stock" --xpm-matched "$FU/e2-xpm" \
  --e5-summary "$FU/e5-real-nfs-r2/e5-summary.json" --copy-common "$FU/e1c"
$PY -I $A/copy_attribution.py "$FU/c1-copy-attribution" "$OUT"
$PY -I $A/model_test.py "$FU" "$OUT"
$PY -I $A/nf_failure.py "$FU/e6r2-nfkill" "$OUT"
$PY -I $A/recovery_regression.py "$FU/e2-xpm" "$FU/e2-xpm-fixed" "$FU/e1z-zero-crossing" "$FU/e1z2-zero-crossing" "$OUT"
echo "Regenerated into $OUT. Compare with: diff -r $REPO/paper/generated $OUT"
