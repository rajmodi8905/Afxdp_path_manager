#!/usr/bin/env bash

bench_repo_dir() {
    cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd
}

bench_load_config() {
    local repo_dir=${1:-$(bench_repo_dir)}
    local config=${BENCH_CONFIG:-"$repo_dir/bench/config/amma.env"}
    [[ -r $config ]] || { echo "missing benchmark config: $config" >&2; return 1; }
    # shellcheck disable=SC1090
    source "$config"
    # Keep the low-rate sender on one CPU: migration across the configured
    # generator pool can select different NIC TX queues and reorder frames.
    export BENCH_PROBE_CPU=${BENCH_PROBE_CPU:-${GEN_BENCH_CPUS%%[-,]*}}
    BENCH_RUNTIME_EXTRA=${BENCH_RUNTIME_EXTRA:-0}
    [[ $BENCH_RUNTIME_EXTRA =~ ^[0-9]+$ && $BENCH_RUNTIME_EXTRA -le 300 ]] || {
        echo "invalid benchmark runtime allowance" >&2; return 64;
    }
}

bench_require_root() {
    [[ ${EUID:-$(id -u)} -eq 0 ]] || {
        echo "this operation requires root" >&2
        return 77
    }
}

bench_measure_paper_point() {
    python3 "$(bench_repo_dir)/bench/paper/measure_point.py" \
        --output "$output" --duration "$duration" --frame-size "$frame_size" \
        --rate-pps "$rate_pps" "$@"
}

bench_validate_state_dir() {
    local state_dir=${1:-}
    [[ -n $state_dir && $state_dir != / && $state_dir != /tmp ]] || {
        echo "refusing unsafe state directory: ${state_dir:-<empty>}" >&2
        return 64
    }
    case $state_dir in
        /tmp/afxdp-bench-*|*/bench/results/*) ;;
        *) echo "state directory must be a benchmark result or /tmp/afxdp-bench-*" >&2; return 64 ;;
    esac
}

bench_current_channels() {
    ethtool -l "$1" 2>/dev/null |
        awk '/Current hardware settings:/{current=1;next} current && $1=="Combined:"{print $2;exit}'
}

bench_interface_pci() {
    local iface=$1 device="/sys/class/net/$iface/device"
    if [[ -e $device ]]; then
        basename "$(readlink -f "$device")"
        return
    fi
    ethtool -i "$iface" 2>/dev/null | awk -F': ' '$1=="bus-info"{print $2;exit}'
}

bench_interface_numa() {
    local iface=$1 pci
    pci=$(bench_interface_pci "$iface")
    [[ -n $pci ]] || return 1
    cat "/sys/bus/pci/devices/$pci/numa_node"
}

bench_register_pid() {
    local state_dir=$1 pid=$2 label=$3 start
    bench_validate_state_dir "$state_dir"
    [[ $pid =~ ^[0-9]+$ && -r /proc/$pid/stat ]] || return 1
    start=$(awk '{print $22}' "/proc/$pid/stat")
    printf '%s\t%s\t%s\n' "$pid" "$start" "$label" >>"$state_dir/pids.tsv"
}

bench_register_runtime_dir() {
    local state_dir=$1 runtime_dir=$2
    bench_validate_state_dir "$state_dir"
    case $runtime_dir in
        /tmp/afxdp-bench-*|*/bench/results/*/runtime/*) ;;
        *) echo "refusing unsafe runtime directory: $runtime_dir" >&2; return 64 ;;
    esac
    printf '%s\n' "$runtime_dir" >>"$state_dir/runtime-dirs"
}
