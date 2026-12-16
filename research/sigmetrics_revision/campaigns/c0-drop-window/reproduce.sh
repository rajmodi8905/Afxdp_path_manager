#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$here/../../../.." && pwd)
sdk=${RTE_SDK:-"$repo/dpdk"}
target=${RTE_TARGET:-x86_64-native-linuxapp-gcc}
include="$sdk/$target/include"
test -f "$include/rte_mbuf.h" || { echo 'Set RTE_SDK to the built pinned DPDK SDK' >&2; exit 1; }
work=$(mktemp -d)
trap 'rm -r -- "$work"' EXIT
"${CC:-cc}" -std=gnu11 -O2 -g -fno-strict-aliasing -ffunction-sections -fdata-sections -Wl,--gc-sections \
    -isystem "$include" -I "$repo/onvm/onvm_nflib" -I "$repo/onvm/lib" \
    "$here/reproduce.c" -o "$work/drop-window"
sha256sum "$work/drop-window" | cut -d ' ' -f 1 | sed 's/^/binary_sha256=/'
timeout --kill-after=2s 5s "$work/drop-window"
