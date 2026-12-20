#!/usr/bin/env bash
set -euo pipefail
repo_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
binary=$(mktemp /tmp/afxdp-core-plan-test.XXXXXX)
trap 'rm -f "$binary"' EXIT
gcc -std=gnu11 -D_GNU_SOURCE -Wall -Wextra -Werror \
    -I"$repo_dir/onvm/onvm_mgr/afxdp" "$repo_dir/tests/core_plan/main.c" -o "$binary"
"$binary"
echo 'Worker core override tests: PASS'
