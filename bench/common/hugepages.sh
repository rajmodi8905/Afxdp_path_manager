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
snapshot="$state_dir/hugepages.tsv"
mount_dir="$state_dir/hugetlbfs"

case $action in
    snapshot)
        mkdir -p "$state_dir"
        : >"$snapshot"
        for file in /sys/devices/system/node/node*/hugepages/hugepages-*/nr_hugepages; do
            [[ -r $file ]] || continue
            printf '%s\t%s\n' "$file" "$(cat "$file")" >>"$snapshot"
        done
        ;;
    prepare)
        bench_require_root
        [[ -s $snapshot ]] || "$0" snapshot "$state_dir"
        hp_file="/sys/devices/system/node/node${DUT_NUMA}/hugepages/hugepages-2048kB/nr_hugepages"
        current=$(cat "$hp_file")
        if (( current < BENCH_HUGEPAGES_2M )); then
            printf '%s\n' "$BENCH_HUGEPAGES_2M" >"$hp_file"
        fi
        mkdir -p "$mount_dir"
        if ! mountpoint -q "$mount_dir"; then
            mount -t hugetlbfs -o pagesize=2M none "$mount_dir"
            : >"$state_dir/hugetlbfs.owned"
        fi
        ;;
    restore)
        bench_require_root
        if [[ -f $state_dir/hugetlbfs.owned ]] && mountpoint -q "$mount_dir"; then
            umount "$mount_dir"
        fi
        if [[ -s $snapshot ]]; then
            while IFS=$'\t' read -r file value; do
                [[ -w $file ]] && printf '%s\n' "$value" >"$file"
            done <"$snapshot"
        fi
        ;;
    *) echo "usage: $0 {snapshot|prepare|restore} STATE_DIR" >&2; exit 64 ;;
esac
