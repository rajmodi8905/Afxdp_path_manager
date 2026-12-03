#!/usr/bin/env bash
set -euo pipefail
repo_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
export ONVM_HOME="$repo_dir"
export RTE_SDK=${RTE_SDK:-"$repo_dir/dpdk"}
export RTE_TARGET=${RTE_TARGET:-x86_64-native-linuxapp-gcc}
[[ -f $RTE_SDK/$RTE_TARGET/.config ]] || {
    echo "Build the pinned DPDK SDK first; see README.md (Building)." >&2; exit 1;
}
for command in make gcc clang pkg-config; do
    command -v "$command" >/dev/null || { echo "Missing build tool: $command" >&2; exit 1; }
done
for package in libxdp libbpf libelf zlib; do
    pkg-config --exists "$package" || { echo "Missing development dependency: $package" >&2; exit 1; }
done
"$repo_dir/scripts/check_combined_forbidden_paths.sh"
for path in onvm/lib onvm/onvm_nflib examples/simple_forward examples/bridge; do
    make -e -C "$repo_dir/$path" -j"${JOBS:-2}" CONFIG_RTE_LIBRTE_MLX5_PMD=n
done
make -C "$repo_dir/onvm/onvm_mgr/afxdp"
make -e -C "$repo_dir/onvm/onvm_mgr" -j"${JOBS:-2}" MODE=COMBINED \
    VALIDATION="${VALIDATION:-0}" CONFIG_RTE_LIBRTE_MLX5_PMD=n
echo "Built $repo_dir/onvm/onvm_mgr/build/onvm_mgr_combined"
