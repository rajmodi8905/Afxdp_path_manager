#!/usr/bin/env bash
set -euo pipefail

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../../.." && pwd)
run_id=${RUN_ID:-$(date -u +%Y%m%dT%H%M%SZ)}
export LOG_DIR=${LOG_DIR:-"$repo_dir/bench/.build/crosschain/$run_id"}
exec "$repo_dir/scripts/build_combined_release.sh"
