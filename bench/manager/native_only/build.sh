#!/usr/bin/env bash
set -euo pipefail

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../../.." && pwd)

if [[ ${EUID:-$(id -u)} -eq 0 ]]; then
    echo "build native-only manager as the normal repository user" >&2
    exit 77
fi

export LOG_DIR=${LOG_DIR:-"$repo_dir/logs/stage-07/$(date -u +%Y%m%dT%H%M%SZ)-release-build"}
exec "$repo_dir/scripts/build_combined_release.sh"
