#!/usr/bin/env bash
set -euo pipefail
script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../../.." && pwd)
build_root=${ONVM_AFXDP_BUILD_ROOT:-"$repo_dir/bench/.build/onvm_af_xdp"}
sdk="$build_root/upstream/dpdk/x86_64-afxdp-onvm-linuxapp-gcc"
binary=$(mktemp /tmp/afxdp-pmd-adapter-test.XXXXXX)
trap 'rm -f "$binary"' EXIT
gcc -O2 -Wall -Wextra -Werror -I"$sdk/include" -include "$sdk/include/rte_config.h" \
    "$script_dir/initialization.c" "$script_dir/test_initialization.c" -o "$binary"
"$binary"
