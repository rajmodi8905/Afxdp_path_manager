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

# BENCH_CHANNEL_OVERRIDES="IFACE=N[,IFACE=N]" (P5 E4 --tcp-queue): keep N
# channels on IFACE instead of BENCH_QUEUE_COUNT. The override must equal the
# interface's current count, i.e. it only preserves a configuration an outer
# root step (bench/p5/tcp_queue.py) owns; this script never creates it.
desired_channels() {
    local iface=$1 entry
    IFS=',' read -ra entries <<<"${BENCH_CHANNEL_OVERRIDES:-}"
    for entry in "${entries[@]}"; do
        [[ -n $entry ]] || continue
        [[ $entry =~ ^([A-Za-z0-9_.-]+)=([0-9]+)$ ]] || { echo "invalid BENCH_CHANNEL_OVERRIDES entry: $entry" >&2; return 64; }
        if [[ ${BASH_REMATCH[1]} == "$iface" ]]; then
            printf '%s\n' "${BASH_REMATCH[2]}"
            return 0
        fi
    done
    printf '%s\n' "$BENCH_QUEUE_COUNT"
}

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
        for iface in "${interfaces[@]}"; do
            current=$(bench_current_channels "$iface")
            desired=$(desired_channels "$iface")
            if [[ $desired != "$BENCH_QUEUE_COUNT" ]]; then
                (( current == desired )) || {
                    echo "channel override $iface=$desired but $iface has $current channels" >&2
                    exit 1
                }
                continue
            fi
            if (( current != desired )); then
                ethtool -L "$iface" combined "$desired"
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
