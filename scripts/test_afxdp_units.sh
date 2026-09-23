#!/usr/bin/env bash
set -euo pipefail

repo_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
test_bin=$(mktemp /tmp/afxdp-helper-test.XXXXXX)
trap 'rm -f "$test_bin"' EXIT

gcc -std=gnu11 -Wall -Wextra -Werror \
    $(pkg-config --cflags libxdp libbpf) \
    -I"$repo_dir/onvm/onvm_mgr/afxdp" \
    "$repo_dir/tests/test_afxdp_helpers.c" -o "$test_bin"
"$test_bin"
echo "AF_XDP helper tests: PASS"
