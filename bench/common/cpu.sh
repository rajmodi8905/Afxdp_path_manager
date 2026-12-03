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
snapshot="$state_dir/cpu-governors.tsv"

case $action in
    snapshot)
        mkdir -p "$state_dir"
        : >"$snapshot"
        for file in /sys/devices/system/cpu/cpufreq/policy*/scaling_governor; do
            [[ -r $file ]] || continue
            printf '%s\t%s\n' "$file" "$(cat "$file")" >>"$snapshot"
        done
        if [[ -r /sys/devices/system/cpu/smt/active ]]; then
            cat /sys/devices/system/cpu/smt/active >"$state_dir/smt-active"
        fi
        ;;
    prepare)
        bench_require_root
        [[ -e $snapshot ]] || "$0" snapshot "$state_dir"
        if [[ ${BENCH_FIX_GOVERNOR:-0} == 1 ]]; then
            while IFS=$'\t' read -r file _; do
                [[ -w $file ]] && printf '%s\n' "$BENCH_CPU_GOVERNOR" >"$file"
            done <"$snapshot"
        fi
        ;;
    restore)
        bench_require_root
        [[ -e $snapshot ]] || exit 0
        while IFS=$'\t' read -r file value; do
            [[ -w $file ]] && printf '%s\n' "$value" >"$file"
        done <"$snapshot"
        ;;
    *) echo "usage: $0 {snapshot|prepare|restore} STATE_DIR" >&2; exit 64 ;;
esac
