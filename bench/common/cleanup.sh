#!/usr/bin/env bash
set -uo pipefail

common_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=lib.sh
source "$common_dir/lib.sh"

state_dir=${1:-}
bench_validate_state_dir "$state_dir" || exit $?
status=0

if [[ -s $state_dir/pids.tsv ]]; then
    while IFS=$'\t' read -r pid expected_start _label; do
        [[ $pid =~ ^[0-9]+$ && -r /proc/$pid/stat ]] || continue
        current_start=$(awk '{print $22}' "/proc/$pid/stat" 2>/dev/null) || continue
        [[ $current_start == "$expected_start" ]] || continue
        kill -INT "$pid" 2>/dev/null || true
        for _ in {1..50}; do
            kill -0 "$pid" 2>/dev/null || break
            sleep 0.1
        done
        kill -0 "$pid" 2>/dev/null && kill -TERM "$pid" 2>/dev/null || true
    done <"$state_dir/pids.tsv"
fi

if [[ -s $state_dir/pktgen-threads ]]; then
    while IFS= read -r thread_file; do
        [[ $thread_file == /proc/net/pktgen/kpktgend_* && -w $thread_file ]] &&
            printf '%s\n' rem_device_all >"$thread_file" || true
    done <"$state_dir/pktgen-threads"
fi
if [[ -f $state_dir/pktgen-module.owned ]]; then
    modprobe -r pktgen 2>/dev/null || status=1
fi

if [[ -f $state_dir/capacity-steering.json ]]; then
    python3 "$(bench_repo_dir)/bench/capacity/capacity_support.py" restore "$state_dir" || status=1
fi

for component in xdp nic cpu hugepages; do
    "$common_dir/$component.sh" restore "$state_dir" || status=1
done

if [[ -s $state_dir/runtime-dirs ]]; then
    while IFS= read -r runtime_dir; do
        case $runtime_dir in
            /tmp/afxdp-bench-*|*/bench/results/*/runtime/*)
                [[ -d $runtime_dir ]] && rm -rf -- "$runtime_dir"
                ;;
        esac
    done <"$state_dir/runtime-dirs"
fi

exit "$status"
