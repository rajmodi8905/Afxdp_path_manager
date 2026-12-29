#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
# Build the liveness check for the stock manager against the stock baseline build
# (bench/baselines/onvm_af_xdp/setup.sh). It changes no file of that build, and
# needs neither a NIC nor root. Run as the repository user.
set -euo pipefail
script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../../.." && pwd)
upstream="${ONVM_AFXDP_BUILD_ROOT:-"$repo_dir/bench/.build/onvm_af_xdp"}/upstream"
target=x86_64-afxdp-onvm-linuxapp-gcc
((EUID != 0)) || { echo 'Build as the repository user.' >&2; exit 77; }
[[ -f $upstream/dpdk/$target/.config ]] || { echo 'Run onvm_af_xdp/setup.sh first.' >&2; exit 66; }
make -C "$script_dir" RTE_SDK="$upstream/dpdk" RTE_TARGET="$target" ONVM_HOME="$upstream" \
    USER_FLAGS=-fcommon EXTRA_CFLAGS=-fcommon O="$script_dir/build"
sha256sum "$script_dir/build/nf_supervisor"
