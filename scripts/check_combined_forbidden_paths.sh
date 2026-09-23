#!/usr/bin/env bash
set -euo pipefail

repo_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
sources=(
    "$repo_dir/onvm/onvm_mgr/afxdp/onvm_afxdp.c"
    "$repo_dir/onvm/onvm_mgr/afxdp/onvm_afxdp_frames.c"
    "$repo_dir/onvm/onvm_mgr/afxdp/onvm_combined_dpdk.c"
    "$repo_dir/onvm/onvm_mgr/afxdp/onvm_combined_control.c"
)

if rg -n 'rte_eth_(rx|tx)_burst|rte_eth_dev_(configure|start)|rte_eth_(rx|tx)_queue_setup|net_af_xdp' "${sources[@]}"; then
    echo "forbidden combined datapath reference found" >&2
    exit 1
fi

binary="$repo_dir/onvm/onvm_mgr/build/onvm_mgr_combined"
if [[ -x $binary ]] && nm -u "$binary" | rg 'rte_eth_(rx|tx)_burst'; then
    echo "combined binary imports a forbidden DPDK Ethernet burst symbol" >&2
    exit 1
fi

echo "combined forbidden-path check: PASS"
