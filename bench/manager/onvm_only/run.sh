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

onvm_nfs=${BENCH_ONVM_NFS:-2}
[[ $onvm_nfs =~ ^[1-8]$ ]] || { echo 'BENCH_ONVM_NFS must be 1..8' >&2; exit 64; }
if [[ $onvm_nfs != 2 ]]; then
    : "${BENCH_DUT_LCORES:?explicit core list required}" "${BENCH_ONVM_NF_CORES:?explicit NF cores required}"
fi
export BENCH_ONVM_NFS=$onvm_nfs BENCH_CHAIN_LENGTH=$onvm_nfs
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
[[ $frame_size =~ ^[0-9]+$ && $frame_size -ge 64 && $frame_size -le 1518 ]] || exit 64
[[ $rate_pps =~ ^[0-9]+$ && $rate_pps -gt 0 ]] || exit 64
if [[ -z $packet_count ]]; then packet_count=$((duration * rate_pps)); fi
[[ $packet_count =~ ^[0-9]+$ && $packet_count -gt 0 ]] || exit 64

output=${output:-"$repo_dir/bench/results/b3-manager-onvm-$(date -u +%Y%m%dT%H%M%SZ)"}
output=$(realpath -m "$output")
state_dir="$output/raw/state"
manager=${BENCH_MANAGER_BINARY:-"$repo_dir/onvm/onvm_mgr/build/onvm_mgr_combined"}
bpf_obj=${BENCH_BPF_OBJECT:-"$repo_dir/onvm/onvm_mgr/afxdp/af_xdp_kern.o"}
bench_validate_state_dir "$state_dir"
mkdir -p "$state_dir" "$output/raw" "$output/probe"

[[ -x $manager ]] || {
    echo "missing release manager; run $script_dir/build.sh as the repository user" >&2
    exit 1
}
implementation=${BENCH_IMPLEMENTATION_ROOT:-$repo_dir}
for nf in "$implementation/examples/simple_forward/build/simple_forward" \
          "$implementation/examples/bridge/build/bridge"; do
    [[ -x $nf ]] || { echo "missing ONVM NF build: $nf" >&2; exit 1; }
done
grep -Fqx 'AFXDP_BUILD_MODE=release' < <(strings "$manager") || {
    echo "ONVM-only benchmark refuses a validation manager build" >&2
    exit 1
}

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
current_channels=$(bench_current_channels "$DUT_DPDK")
[[ $current_channels =~ ^[0-9]+$ ]] || { echo "cannot read $DUT_DPDK channels" >&2; exit 1; }
if (( current_channels != BENCH_QUEUE_COUNT )); then
    ethtool -L "$DUT_DPDK" combined "$BENCH_QUEUE_COUNT"
fi

BENCHMARK=b3-manager-onvm VARIANT=combined_manager_onvm_only \
BENCH_GENERATOR=raw-af-packet-correctness-probe \
BENCH_DURATION_SECONDS="$duration" python3 "$common_dir/metadata.py" \
    --output "$output/metadata.json" --benchmark b3-manager-onvm \
    --variant combined_manager_onvm_only --frame-size "$frame_size" --run 1
"$common_dir/counters.sh" --output "$output/raw/nic-before.json" \
    --interfaces "$DUT_DPDK" "$GEN_DPDK"

file_prefix="b3_onvm_$(basename "$output" | tr -c '[:alnum:]' '_')"
ulimit -l unlimited
env AFXDP_HUGE_DIR="$state_dir/hugetlbfs" \
    AFXDP_PROFILE_INGRESS_DIR="$output/raw" \
    AFXDP_FILE_PREFIX="$file_prefix" AFXDP_CHILD_LOG_DIR="$output/raw" \
    AFXDP_CROSSCHAIN_MODE=off AFXDP_ONVM_NF_CORES="${BENCH_ONVM_NF_CORES:-30,31}" \
    AFXDP_MANAGER_CORE="${BENCH_MANAGER_CORE:-27}" \
    AFXDP_PORT1_RX_CORE="${BENCH_PORT1_RX_CORE:-}" AFXDP_PORT1_TX_CORE="${BENCH_PORT1_TX_CORE:-}" \
    stdbuf -oL -eL "$manager" -l "${BENCH_DUT_LCORES:-27-31}" -n 4 --master-lcore "${BENCH_EAL_MASTER_CORE:-27}" \
    --huge-dir="$state_dir/hugetlbfs" --file-prefix="$file_prefix" -- \
    -d "$DUT_AF_XDP" -D "$DUT_DPDK" -Q 0 -N -z \
    -f "$bpf_obj" -P "${BENCH_XDP_PROG:-xdp_sock_prog}" \
    --bench-onvm-only -L "$onvm_nfs" -R 10 -v -t "$((duration + 8 + BENCH_RUNTIME_EXTRA))" \
    >"$output/raw/manager.log" 2>&1 &
app_pid=$!
manager_pid=$app_pid
printf '%s\n' "$manager_pid" >"$output/raw/manager.pid"
bench_register_pid "$state_dir" "$app_pid" b3-manager-onvm

ready=0
for _ in {1..200}; do
    if ! kill -0 "$app_pid" 2>/dev/null; then
        wait "$app_pid" || true
        cat "$output/raw/manager.log" >&2
        echo "ONVM-only manager exited before readiness" >&2
        exit 1
    fi
    if grep -Fq '"onvm_only_audit":true' "$output/raw/manager.log"; then
        ready=1
        break
    fi
    sleep 0.1
done
((ready == 1)) || { echo "ONVM-only manager readiness timeout" >&2; exit 1; }
"$common_dir/xdp.sh" mark-owned "$state_dir" "$DUT_DPDK"
ip -details link show dev "$DUT_AF_XDP" >"$output/raw/port0-link-during.txt"
ip -details link show dev "$DUT_DPDK" >"$output/raw/port1-link-during.txt"
if grep -Eq 'prog/xdp|xdp id|xdpdrv|xdpgeneric|xdpoffload' "$output/raw/port0-link-during.txt"; then
    echo "Port 0 unexpectedly has an XDP attachment" >&2
    exit 1
fi
grep -Eq 'prog/xdp|xdp id|xdpdrv|xdpgeneric|xdpoffload' "$output/raw/port1-link-during.txt" || {
    echo "Port 1 has no XDP attachment" >&2
    exit 1
}
ps -e -o pid=,ppid=,comm=,args= >"$output/raw/processes-ready.txt"

if [[ ${BENCH_POINT_MODE:-0} == 1 ]]; then
    bench_measure_paper_point --stop-pid "$app_pid"
    exit 0
fi

"$common_dir/perf.sh" --output "$output/raw/perf.csv" --duration "$duration" &
perf_pid=$!
bench_register_pid "$state_dir" "$perf_pid" perf-stat

peer_mac=$(cat "/sys/class/net/$DUT_DPDK/address")
taskset -c "$BENCH_PROBE_CPU" python3 "$probe" --interface "$GEN_DPDK" --peer-mac "$peer_mac" \
    --output "$output/probe" --count "$packet_count" --rate-pps "$rate_pps" \
    --frame-size "$frame_size" --path-id 7 --expected-hops "$onvm_nfs" --timeout 3 \
    >"$output/raw/probe.log"
ps -e -o pid=,ppid=,comm=,args= >"$output/raw/processes-after-traffic.txt"

wait "$perf_pid"
perf_pid=
if ! wait "$app_pid"; then
    cat "$output/raw/manager.log" >&2
    echo "ONVM-only manager failed" >&2
    exit 1
fi
app_pid=

"$common_dir/counters.sh" --output "$output/raw/nic-after.json" \
    --interfaces "$DUT_DPDK" "$GEN_DPDK"
"$common_dir/latency.sh" "$output/probe/latency-us.txt" \
    "$output/raw/latency.json"

python3 "$script_dir/audit.py" --log "$output/raw/manager.log" \
    --validation "$output/probe/validation.json" --manager-pid "$manager_pid" \
    --process-snapshot "$output/raw/processes-ready.txt" \
    --process-snapshot "$output/raw/processes-after-traffic.txt" \
    --port0-link "$output/raw/port0-link-during.txt" --expected-nfs "$onvm_nfs" \
    --output "$output/onvm-only-summary.json"

received=$(python3 - "$output/probe/validation.json" <<'PY_VALIDATION'
import json
import pathlib
import sys
result = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
if not result.get("passed"):
    raise SystemExit("sequence/path/hop validation failed")
print(result["valid_packets"])
PY_VALIDATION
)
python3 "$common_dir/result_writer.py" --metadata "$output/metadata.json" \
    --perf "$output/raw/perf.csv" \
    --counters-before "$output/raw/nic-before.json" \
    --counters-after "$output/raw/nic-after.json" \
    --rx-interface "$DUT_DPDK" --duration "$duration" \
    --offered-packets "$packet_count" --received-packets "$received" \
    --latency "$output/raw/latency.json" \
    --validation "$output/probe/validation.json" \
    --output "$output/b3-manager-onvm.csv"

"$common_dir/xdp.sh" assert-clean "$state_dir"
echo "B3 manager ONVM-only PASS: $output"
