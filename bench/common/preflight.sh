#!/usr/bin/env bash
set -euo pipefail

repo_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
output=${1:-"$repo_dir/bench/results/preflight-$(date -u +%Y%m%dT%H%M%SZ)/metadata.json"}

python3 "$repo_dir/bench/common/metadata.py" --output "$output"
echo "metadata snapshot: $output"
