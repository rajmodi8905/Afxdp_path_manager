#!/usr/bin/env bash
set -euo pipefail
repo_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
sdk=${RTE_SDK:-"$repo_dir/dpdk"}
target=${RTE_TARGET:-x86_64-native-linuxapp-gcc}
test_bin=$(mktemp /tmp/afxdp-chain-layout-test.XXXXXX)
trap 'rm -f "$test_bin"' EXIT
gcc -std=gnu11 -O1 -g -Wall -Wextra -Werror -march=native \
    -ffunction-sections -fdata-sections -Wl,--gc-sections \
    -include "$sdk/$target/include/rte_config.h" \
    -I"$sdk/$target/include" -I"$repo_dir/onvm/onvm_nflib" -I"$repo_dir/onvm/lib" \
    "$repo_dir/tests/chain_layout/main.c" \
    "$repo_dir/onvm/onvm_nflib/onvm_sc_common.c" -o "$test_bin"
"$test_bin"
echo 'Service-chain lengths 1..8 layout: PASS'
