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
snapshot="$state_dir/nic-channels.tsv"
interfaces=("$DUT_AF_XDP" "$DUT_DPDK" "$GEN_AF_XDP" "$GEN_DPDK")

case $action in
    snapshot)
        mkdir -p "$state_dir/nic-before"
        : >"$snapshot"
        for iface in "${interfaces[@]}"; do
            count=$(bench_current_channels "$iface")
            [[ $count =~ ^[0-9]+$ ]] || { echo "cannot read channels for $iface" >&2; exit 1; }
            printf '%s\t%s\n' "$iface" "$count" >>"$snapshot"
            ethtool -S "$iface" >"$state_dir/nic-before/$iface.txt"
        done
        ;;
    prepare)
        bench_require_root
        [[ -s $snapshot ]] || "$0" snapshot "$state_dir"
        for iface in "$DUT_AF_XDP" "$DUT_DPDK"; do
            current=$(bench_current_channels "$iface")
            if (( current != BENCH_QUEUE_COUNT )); then
                ethtool -L "$iface" combined "$BENCH_QUEUE_COUNT"
            fi
        done
        ;;
    capture-after)
        mkdir -p "$state_dir/nic-after"
        for iface in "${interfaces[@]}"; do
            ethtool -S "$iface" >"$state_dir/nic-after/$iface.txt"
        done
        ;;
    restore)
        bench_require_root
        [[ -s $snapshot ]] || exit 0
        while IFS=$'\t' read -r iface count; do
            current=$(bench_current_channels "$iface")
            if [[ $current =~ ^[0-9]+$ ]] && (( current != count )); then
                ethtool -L "$iface" combined "$count"
            fi
        done <"$snapshot"
        ;;
    *) echo "usage: $0 {snapshot|prepare|capture-after|restore} STATE_DIR" >&2; exit 64 ;;
esac
