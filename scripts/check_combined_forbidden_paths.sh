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

# Zero copy: no payload copy helper may exist in or return to the combined
# manager. The copy helpers (onvm_combined_copy.h) were removed; any use of
# them, of rte_memcpy or of mbuf linearization in the manager fails here.
zc_sources=("$repo_dir"/onvm/onvm_mgr/afxdp/*.c "$repo_dir"/onvm/onvm_mgr/afxdp/*.h "$repo_dir/onvm/onvm_mgr/main.c")
if [[ -e $repo_dir/onvm/onvm_mgr/afxdp/onvm_combined_copy.h ]]; then
    echo "onvm_combined_copy.h is back; the combined datapath must stay zero copy" >&2
    exit 1
fi
if rg -n 'combined_copy_|combined_mbuf_payload_length|rte_memcpy|rte_pktmbuf_linearize|rte_pktmbuf_append|rte_pktmbuf_alloc\b' "${zc_sources[@]}"; then
    echo "payload copy/allocation helper found in the zero-copy combined manager" >&2
    exit 1
fi

binary="$repo_dir/onvm/onvm_mgr/build/onvm_mgr_combined"
if [[ -x $binary ]] && nm -u "$binary" | rg 'rte_eth_(rx|tx)_burst'; then
    echo "combined binary imports a forbidden DPDK Ethernet burst symbol" >&2
    exit 1
fi

echo "combined forbidden-path and zero-copy check: PASS"
