#!/usr/bin/env bash
set -euo pipefail

repo_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
# grep returns 1 for no matches, but >1 for an error. Treat scanner errors
# (including unreadable input) as failures, never as a clean source audit.
command -v grep >/dev/null || { echo 'Missing source scanner: grep' >&2; exit 1; }
reject_matches() {
    local pattern=$1 message=$2 status=0
    shift 2
    grep -En "$pattern" "$@" || status=$?
    case $status in
        0) echo "$message" >&2; exit 1 ;;
        1) ;;
        *) echo "Source scanner failed (status $status)" >&2; exit "$status" ;;
    esac
}
sources=(
    "$repo_dir/onvm/onvm_mgr/afxdp/onvm_afxdp.c"
    "$repo_dir/onvm/onvm_mgr/afxdp/onvm_afxdp_frames.c"
    "$repo_dir/onvm/onvm_mgr/afxdp/onvm_combined_dpdk.c"
    "$repo_dir/onvm/onvm_mgr/afxdp/onvm_combined_control.c"
)

reject_matches 'rte_eth_(rx|tx)_burst|rte_eth_dev_(configure|start)|rte_eth_(rx|tx)_queue_setup|net_af_xdp' \
    'forbidden combined datapath reference found' "${sources[@]}"

# Zero copy: no payload copy helper may exist in or return to the combined
# manager. The copy helpers (onvm_combined_copy.h) were removed; any use of
# them, of rte_memcpy or of mbuf linearization in the manager fails here.
zc_sources=("$repo_dir"/onvm/onvm_mgr/afxdp/*.c "$repo_dir"/onvm/onvm_mgr/afxdp/*.h "$repo_dir/onvm/onvm_mgr/main.c")
if [[ -e $repo_dir/onvm/onvm_mgr/afxdp/onvm_combined_copy.h ]]; then
    echo "onvm_combined_copy.h is back; the combined datapath must stay zero copy" >&2
    exit 1
fi
reject_matches 'combined_copy_|combined_mbuf_payload_length|rte_memcpy|rte_pktmbuf_linearize|rte_pktmbuf_append|rte_pktmbuf_alloc\b' \
    'payload copy/allocation helper found in the zero-copy combined manager' "${zc_sources[@]}"

binary="$repo_dir/onvm/onvm_mgr/build/onvm_mgr_combined"
if [[ -x $binary ]]; then
    command -v nm >/dev/null || { echo 'Missing binary scanner: nm' >&2; exit 1; }
    symbols=$(nm -u "$binary") || { echo 'Binary symbol scan failed' >&2; exit 1; }
    reject_matches 'rte_eth_(rx|tx)_burst' \
        'combined binary imports a forbidden DPDK Ethernet burst symbol' <<< "$symbols"
fi

echo "combined forbidden-path and zero-copy check: PASS"
