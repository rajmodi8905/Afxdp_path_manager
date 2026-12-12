#!/usr/bin/env bash
set -euo pipefail

if [[ ${EUID:-$(id -u)} -eq 0 ]]; then
    echo "build Stage 14 as the normal repository user" >&2
    exit 77
fi

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../../.." && pwd)
target=x86_64-generator-linuxapp-gcc
# A worktree without a built DPDK submodule may name the same DPDK tree explicitly.
sdk=${AFXDP_BASELINE_DPDK_SDK:-$repo_dir/dpdk}

[[ -f $sdk/$target/include/rte_kni.h ]] || {
    echo "existing DPDK KNI target is missing; installation is not attempted" >&2
    exit 69
}
[[ -r $repo_dir/bench/.build/kni_bridge/build-manifest.json ]] || {
    echo "Stage 13 KNI compatibility build is missing; run its setup.sh" >&2
    exit 66
}
make -C "$script_dir" all RTE_SDK="$sdk" RTE_TARGET="$target"
for artifact in "$script_dir/build/kni_nic" \
                "$script_dir/kni_reflector_kern.o" \
                "$script_dir/reflector_loader"; do
    [[ -x $artifact || -r $artifact ]] || {
        echo "missing Stage 14 build artifact: $artifact" >&2
        exit 1
    }
done
echo "Stage 14 build PASS"
