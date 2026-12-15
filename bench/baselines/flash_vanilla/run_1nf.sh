#!/usr/bin/env bash
set -euo pipefail
script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
exec env FLASH_BENCH_KIND=one "$script_dir/run.sh" "$@"
