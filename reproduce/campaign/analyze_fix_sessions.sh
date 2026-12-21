#!/bin/bash
# Summarize the independent E2 sessions and regenerate the paper's cross-session macros.
#   analyze_fix_sessions.sh OUTPUT_DIR SESSION_DIR...
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
out=$1; shift
(($# >= 1)) || { echo "usage: $0 OUTPUT_DIR SESSION_DIR..." >&2; exit 64; }
args=(); for session in "$@"; do args+=(--session "$session"); done
python3 -B "$here/summarize_e2.py" "${args[@]}" --output "$out"
python3 -B "$here/cross_session_e2.py" --paired "$out/paired-observations.csv" --output "$out"
python3 -B "$here/emit_cross_session_tex.py" --cross-session "$out/cross-session.csv" \
    --macros "$out/cross-session-macros.tex" --table "$out/cross-session-table.tex"
echo "wrote $out/cross-session.md and the TeX files; copy them to paper/generated/ after review"
