#!/usr/bin/env bash
# Patched FLASH AF_XDP-US 2-stage chain (NOT vanilla FLASH; see afxdp-us-fixes.patch).
set -euo pipefail
script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
exec env FLASH_BENCH_KIND=afxdp-us-fixed FLASH_US_STAGES=2 "$script_dir/run.sh" "$@"
