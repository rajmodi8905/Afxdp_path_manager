#!/usr/bin/env bash
set -euo pipefail

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../../.." && pwd)
common_dir="$repo_dir/bench/common"
probe="$repo_dir/bench/baselines/xdp_redirect/probe.py"
# shellcheck source=../../common/lib.sh
source "$common_dir/lib.sh"
bench_load_config "$repo_dir"
bench_require_root

output=
duration=10
frame_size=64
rate_pps=100
packet_count=
while (($#)); do
    case $1 in
        --output) output=${2:?missing output}; shift 2 ;;
        --duration) duration=${2:?missing duration}; shift 2 ;;
        --frame-size) frame_size=${2:?missing frame size}; shift 2 ;;
        --rate-pps) rate_pps=${2:?missing rate}; shift 2 ;;
        --count) packet_count=${2:?missing count}; shift 2 ;;
        -h|--help)
            echo "usage: $0 [--output DIR] [--duration SEC] [--frame-size N] [--rate-pps N] [--count N]"
            exit 0
            ;;
        *) echo "unknown option: $1" >&2; exit 64 ;;
    esac
done

[[ $duration =~ ^[0-9]+$ && $duration -gt 0 ]] || exit 64
[[ $frame_size =~ ^[0-9]+$ && $frame_size -ge 64 && $frame_size -le 1518 ]] || exit 64  # 1518 = 1514 B data + FCS
[[ $rate_pps =~ ^[0-9]+$ && $rate_pps -gt 0 ]] || exit 64
if [[ -z $packet_count ]]; then packet_count=$((duration * rate_pps)); fi
[[ $packet_count =~ ^[0-9]+$ && $packet_count -gt 0 ]] || exit 64

output=${output:-"$repo_dir/bench/results/stage11-crosschain-$(date -u +%Y%m%dT%H%M%SZ)"}
output=$(realpath -m "$output")
state_dir="$output/raw/state"
manager="$repo_dir/onvm/onvm_mgr/build/onvm_mgr_combined"
bpf_obj="$repo_dir/onvm/onvm_mgr/afxdp/af_xdp_kern.o"
bench_validate_state_dir "$state_dir"
mkdir -p "$state_dir" "$output/raw" "$output/probe"

for artifact in "$manager" "$bpf_obj" \
                "$repo_dir/examples/simple_forward/build/simple_forward" \
                "$repo_dir/examples/bridge/build/bridge"; do
    [[ -x $artifact || -r $artifact ]] || {
        echo "missing combined artifact: $artifact; run build.sh as the repository user" >&2
        exit 1
    }
done
grep -Fqx 'AFXDP_BUILD_MODE=release' < <(strings "$manager") || {
    echo "cross-chain benchmark refuses a validation manager build" >&2
    exit 1
}
default_iface=$(ip route show default | awk '{for(i=1;i<=NF;i++) if($i=="dev"){print $(i+1); exit}}')
case $default_iface in
    "$DUT_AF_XDP"|"$DUT_DPDK"|"$GEN_AF_XDP"|"$GEN_DPDK")
        echo "refusing benchmark interface used by the default route: $default_iface" >&2
        exit 1
        ;;
esac

app_pid=
perf_pid=
cleanup() {
    local status=$?
    trap - EXIT INT TERM
    set +e
    for pid in "${perf_pid:-}" "${app_pid:-}"; do
        if [[ -n $pid ]] && kill -0 "$pid" 2>/dev/null; then
            kill -INT "$pid"
            wait "$pid"
        fi
    done
    "$common_dir/cleanup.sh" "$state_dir" || status=1
    if [[ -n ${SUDO_UID:-} ]]; then
        chown -R "$SUDO_UID:${SUDO_GID:-$SUDO_UID}" "$output" 2>/dev/null
    fi
    exit "$status"
}
trap cleanup EXIT INT TERM

"$common_dir/xdp.sh" snapshot "$state_dir"
"$common_dir/nic.sh" snapshot "$state_dir"
"$common_dir/cpu.sh" snapshot "$state_dir"
"$common_dir/hugepages.sh" snapshot "$state_dir"
"$common_dir/cpu.sh" prepare "$state_dir"
"$common_dir/hugepages.sh" prepare "$state_dir"
"$common_dir/nic.sh" prepare "$state_dir"

BENCHMARK=b4-crosschain VARIANT=instrumented_zero_copy \
BENCH_GENERATOR=raw-af-packet-cross-port-correctness-probe \
BENCH_CHAIN_LENGTH=4 BENCH_DURATION_SECONDS="$duration" \
python3 "$common_dir/metadata.py" \
    --output "$output/metadata.json" --benchmark b4-crosschain \
    --variant instrumented_zero_copy --frame-size "$frame_size" --run 1
"$common_dir/counters.sh" --output "$output/raw/nic-before.json" \
    --interfaces "$DUT_AF_XDP" "$DUT_DPDK" "$GEN_AF_XDP" "$GEN_DPDK"
ip route show default >"$output/raw/default-route-before.txt"

file_prefix="stage11_$(basename "$output" | tr -c '[:alnum:]' '_')"
ulimit -l unlimited
env AFXDP_HUGE_DIR="$state_dir/hugetlbfs" \
    AFXDP_FILE_PREFIX="$file_prefix" AFXDP_CHILD_LOG_DIR="$output/raw" \
    AFXDP_CROSSCHAIN_MODE=o2a AFXDP_O2A_AFTER_SERVICE=2 \
    AFXDP_O2A_TARGET_NATIVE=0 AFXDP_MANAGER_CORE=23 \
    AFXDP_NATIVE_NF_CORES=26,27 AFXDP_ONVM_NF_CORES=30,31 \
    stdbuf -oL -eL "$manager" -l 23-31 -n 4 --master-lcore 23 \
    --huge-dir="$state_dir/hugetlbfs" --file-prefix="$file_prefix" -- \
    -d "$DUT_AF_XDP" -D "$DUT_DPDK" -Q 0 -N -z -f "$bpf_obj" \
    -C simple_forward,simple_forward -L 2 -R 10 -v -t "$((duration + 10))" \
    >"$output/raw/manager.log" 2>&1 &
app_pid=$!
manager_pid=$app_pid
printf '%s\n' "$manager_pid" >"$output/raw/manager.pid"
bench_register_pid "$state_dir" "$app_pid" stage11-crosschain-manager

ready=0
for _ in {1..300}; do
    if ! kill -0 "$app_pid" 2>/dev/null; then
        wait "$app_pid" || true
        cat "$output/raw/manager.log" >&2
        echo "cross-chain manager exited before readiness" >&2
        exit 1
    fi
    if grep -Fq 'Cross-chain IPC ready: mode=o2a' "$output/raw/manager.log"; then
        ready=1
        break
    fi
    sleep 0.1
done
((ready == 1)) || { echo "cross-chain manager readiness timeout" >&2; exit 1; }
"$common_dir/xdp.sh" mark-owned "$state_dir" "$DUT_AF_XDP"
"$common_dir/xdp.sh" mark-owned "$state_dir" "$DUT_DPDK"

ip -details link show dev "$DUT_AF_XDP" >"$output/raw/port0-link-during.txt"
ip -details link show dev "$DUT_DPDK" >"$output/raw/port1-link-during.txt"
for link in "$output/raw/port0-link-during.txt" "$output/raw/port1-link-during.txt"; do
    grep -Eq 'prog/xdp|xdp id|xdpdrv|xdpgeneric|xdpoffload' "$link" || {
        echo "benchmark port has no XDP attachment: $link" >&2
        exit 1
    }
done
ps -e -o pid=,ppid=,comm=,args= >"$output/raw/processes-ready.txt"

"$common_dir/perf.sh" --output "$output/raw/perf.csv" --duration "$duration" &
perf_pid=$!
bench_register_pid "$state_dir" "$perf_pid" perf-stat

ingress_mac=$(cat "/sys/class/net/$DUT_DPDK/address")
egress_generator_mac=$(cat "/sys/class/net/$GEN_AF_XDP/address")
python3 "$probe" --interface "$GEN_DPDK" \
    --receive-interface "$GEN_AF_XDP" --source-mac "$egress_generator_mac" \
    --peer-mac "$ingress_mac" --output "$output/probe" \
    --count "$packet_count" --rate-pps "$rate_pps" --frame-size "$frame_size" \
    --path-id 9 --expected-hops 4 --timeout 3 >"$output/raw/probe.log"
ps -e -o pid=,ppid=,comm=,args= >"$output/raw/processes-after-traffic.txt"

wait "$perf_pid"
perf_pid=
if ! wait "$app_pid"; then
    cat "$output/raw/manager.log" >&2
    echo "cross-chain manager failed" >&2
    exit 1
fi
app_pid=

"$common_dir/counters.sh" --output "$output/raw/nic-after.json" \
    --interfaces "$DUT_AF_XDP" "$DUT_DPDK" "$GEN_AF_XDP" "$GEN_DPDK"
"$common_dir/latency.sh" "$output/probe/latency-us.txt" \
    "$output/raw/latency.json"
ip route show default >"$output/raw/default-route-after.txt"

mapfile -t nf_logs < <(
    find "$output/raw" -maxdepth 1 -type f \
        -name 'onvm-parent-*-service-*-pid-*.stdout' -print | sort
)
(( ${#nf_logs[@]} == 2 )) || {
    echo "expected exactly two ONVM child stdout logs, found ${#nf_logs[@]}" >&2
    exit 1
}
audit_args=(
    --log "$output/raw/manager.log"
    --validation "$output/probe/validation.json"
    --manager-pid "$manager_pid"
    --process-snapshot "$output/raw/processes-ready.txt"
    --process-snapshot "$output/raw/processes-after-traffic.txt"
    --route-before "$output/raw/default-route-before.txt"
    --route-after "$output/raw/default-route-after.txt"
    --port-link "$output/raw/port0-link-during.txt"
    --port-link "$output/raw/port1-link-during.txt"
    --output "$output/crosschain-summary.json"
)
for log in "${nf_logs[@]}"; do audit_args+=(--nf-log "$log"); done
python3 "$script_dir/audit.py" "${audit_args[@]}"

"$common_dir/xdp.sh" assert-clean "$state_dir"
echo "Stage 11 cross-runtime instrumentation PASS: $output"
