#!/usr/bin/env bash
set -euo pipefail

common_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=lib.sh
source "$common_dir/lib.sh"

action=${1:-}
state_dir=${2:-}
bench_validate_state_dir "$state_dir"
repo_dir=$(bench_repo_dir)
bench_load_config "$repo_dir"
interfaces=("$DUT_AF_XDP" "$DUT_DPDK" "$GEN_AF_XDP" "$GEN_DPDK")

has_xdp() {
    ip -details link show dev "$1" | grep -Eq 'prog/xdp|xdp id|xdpdrv|xdpgeneric|xdpoffload'
}

case $action in
    snapshot)
        mkdir -p "$state_dir/xdp-before"
        for iface in "${interfaces[@]}"; do
            ip -details link show dev "$iface" >"$state_dir/xdp-before/$iface.txt"
            if has_xdp "$iface"; then
                echo "refusing unexpected XDP attachment on $iface" >&2
                exit 1
            fi
        done
        ;;
    assert-clean)
        for iface in "${interfaces[@]}"; do
            if has_xdp "$iface"; then
                echo "unexpected XDP attachment on $iface" >&2
                exit 1
            fi
        done
        ;;
    mark-owned)
        iface=${3:-}
        [[ " ${interfaces[*]} " == *" $iface "* ]] || { echo "unknown interface: $iface" >&2; exit 64; }
        mkdir -p "$state_dir/xdp-owned"
        : >"$state_dir/xdp-owned/$iface"
        ;;
    restore)
        bench_require_root
        if [[ -d $state_dir/xdp-owned ]]; then
            for marker in "$state_dir"/xdp-owned/*; do
                [[ -e $marker ]] || continue
                iface=$(basename "$marker")
                if has_xdp "$iface"; then
                    ip link set dev "$iface" xdp off
                fi
            done
        fi
        ;;
    *) echo "usage: $0 {snapshot|assert-clean|mark-owned|restore} STATE_DIR [IFACE]" >&2; exit 64 ;;
esac
