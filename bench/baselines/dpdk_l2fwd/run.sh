#!/usr/bin/env bash
set -euo pipefail

baseline_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$baseline_dir/../../.." && pwd)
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
[[ $frame_size =~ ^[0-9]+$ && $frame_size -ge 64 && $frame_size -le 1518 ]] || exit 64
[[ $rate_pps =~ ^[0-9]+$ && $rate_pps -gt 0 ]] || exit 64
if [[ -z $packet_count ]]; then packet_count=$((duration * rate_pps)); fi
[[ $packet_count =~ ^[0-9]+$ && $packet_count -gt 0 ]] || exit 64

output=${output:-"$repo_dir/bench/results/b1-dpdk-$(date -u +%Y%m%dT%H%M%SZ)"}
output=$(realpath -m "$output")
state_dir="$output/raw/state"
bench_validate_state_dir "$state_dir"
mkdir -p "$state_dir" "$output/raw" "$output/probe"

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

# A worktree without a built DPDK submodule may name the same DPDK tree explicitly.
make -C "$baseline_dir" all RTE_SDK="${AFXDP_BASELINE_DPDK_SDK:-$repo_dir/dpdk}" \
    RTE_TARGET=x86_64-generator-linuxapp-gcc
binary="$baseline_dir/build/bench_dpdk_l2fwd"
[[ -x $binary ]] || { echo "missing DPDK l2fwd binary" >&2; exit 1; }

BENCHMARK=b1-dpdk VARIANT=dpdk_l2fwd BENCH_GENERATOR=raw-af-packet-correctness-probe \
BENCH_DURATION_SECONDS="$duration" python3 "$common_dir/metadata.py" \
    --output "$output/metadata.json" --benchmark b1-dpdk --variant dpdk_l2fwd \
    --frame-size "$frame_size" --run 1
"$common_dir/counters.sh" --output "$output/raw/nic-before.json" \
    --interfaces "$DUT_DPDK" "$GEN_DPDK"

file_prefix="b1_dpdk_$(basename "$output" | tr -c '[:alnum:]' '_')"
ulimit -l unlimited
"$binary" -l 24,25 -n 4 -w "$DUT_DPDK_PCI" \
    --file-prefix "$file_prefix" --huge-dir "$state_dir/hugetlbfs" -- \
    --duration "$((duration + 2 + BENCH_RUNTIME_EXTRA))" --stats "$output/raw/app-stats.json" \
    >"$output/raw/app.log" 2>&1 &
app_pid=$!
bench_register_pid "$state_dir" "$app_pid" dpdk-l2fwd

ready=0
for _ in {1..100}; do
    if ! kill -0 "$app_pid" 2>/dev/null; then
        wait "$app_pid" || true
        cat "$output/raw/app.log" >&2
        echo "DPDK l2fwd exited before readiness" >&2
        exit 1
    fi
    if grep -Fq 'READY ' "$output/raw/app.log"; then
        ready=1
        break
    fi
    sleep 0.1
done
((ready == 1)) || { echo "DPDK l2fwd readiness timeout" >&2; exit 1; }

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
    --frame-size "$frame_size" --path-id 2 --timeout 3 \
    >"$output/raw/probe.log"

wait "$perf_pid"
perf_pid=
wait "$app_pid"
app_pid=

"$common_dir/counters.sh" --output "$output/raw/nic-after.json" \
    --interfaces "$DUT_DPDK" "$GEN_DPDK"
"$common_dir/latency.sh" "$output/probe/latency-us.txt" \
    "$output/raw/latency.json"
received=$(python3 - "$output/probe/validation.json" <<'PY'
import json
import pathlib
import sys
result = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
if not result.get("passed"):
    raise SystemExit("sequence/path/hop validation failed")
print(result["valid_packets"])
PY
)

python3 "$common_dir/result_writer.py" --metadata "$output/metadata.json" \
    --perf "$output/raw/perf.csv" \
    --counters-before "$output/raw/nic-before.json" \
    --counters-after "$output/raw/nic-after.json" \
    --rx-interface "$DUT_DPDK" --duration "$duration" \
    --offered-packets "$packet_count" --received-packets "$received" \
    --latency "$output/raw/latency.json" \
    --validation "$output/probe/validation.json" --output "$output/b1-dpdk.csv"

python3 - "$output/raw/app-stats.json" "$output/probe/validation.json" \
    "$output/forwarding-summary.json" "$BENCH_LOSS_THRESHOLD_PCT" <<'PY'
import json
import pathlib
import sys

stats_path, validation_path, output_path, threshold = sys.argv[1:]
load = lambda path: json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
stats = load(stats_path)
validation = load(validation_path)
expected = validation["expected_packets"]
received = validation["valid_packets"]
loss = (expected - received) * 100 / expected
rx_tx_loss = max(0, stats["rx_packets"] - stats["tx_packets"]) * 100 / stats["rx_packets"]
summary = {
    **stats,
    "returned_valid_packets": received,
    "offered_packets": expected,
    "loss_pct": loss,
    "rx_tx_loss_pct": rx_tx_loss,
    "loss_threshold_pct": float(threshold),
    "sequence_validation_pass": validation["passed"],
}
pathlib.Path(output_path).write_text(
    json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8"
)
anomalies = (
    stats["tx_drops"] + stats["wrong_magic"] + stats["wrong_path_id"]
    + stats["wrong_hop_count"] + stats["duplicates"]
    + stats["out_of_order_packets"] + stats["missing_sequence_numbers"]
)
if not validation["passed"] or anomalies:
    raise SystemExit("DPDK l2fwd correctness counters failed")
if stats["valid_packets"] < expected:
    raise SystemExit("DPDK l2fwd did not validate every offered benchmark frame")
if loss > float(threshold) or rx_tx_loss > float(threshold):
    raise SystemExit("DPDK l2fwd loss threshold exceeded")
PY

"$common_dir/xdp.sh" assert-clean "$state_dir"
echo "B1-DPDK l2fwd PASS: $output"
