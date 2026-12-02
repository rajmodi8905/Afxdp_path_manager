#!/usr/bin/env bash
set -euo pipefail

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../../.." && pwd)
baseline_dir=${XDP_BASELINE_DIR:-$script_dir}
variant=${XDP_VARIANT:-xdp_redirect}
benchmark=${XDP_BENCHMARK:-b1-xdp}
object_name=${XDP_OBJECT_NAME:-xdp_redirect_kern.o}
common_dir="$repo_dir/bench/common"
probe_path=${XDP_PROBE_PATH:-$script_dir/probe.py}
# shellcheck source=../../common/lib.sh
source "$common_dir/lib.sh"
bench_load_config "$repo_dir"

output=
duration=10
frame_size=64
rate_pps=1000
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

bench_require_root
[[ $duration =~ ^[0-9]+$ && $duration -gt 0 ]] || exit 64
[[ $frame_size =~ ^[0-9]+$ && $frame_size -ge 64 && $frame_size -le 1518 ]] || exit 64
[[ $rate_pps =~ ^[0-9]+$ && $rate_pps -gt 0 ]] || exit 64
if [[ -z $packet_count ]]; then packet_count=$((duration * rate_pps)); fi
[[ $packet_count =~ ^[0-9]+$ && $packet_count -gt 0 ]] || exit 64

output=${output:-"$repo_dir/bench/results/$benchmark-$(date -u +%Y%m%dT%H%M%SZ)"}
output=$(realpath -m "$output")
state_dir="$output/raw/state"
bench_validate_state_dir "$state_dir"
mkdir -p "$state_dir" "$output/raw" "$output/probe"

loader_pid=
perf_pid=
cleanup() {
    local status=$?
    trap - EXIT INT TERM
    set +e
    if [[ -n ${loader_pid:-} ]] && kill -0 "$loader_pid" 2>/dev/null; then
        kill -INT "$loader_pid"
        wait "$loader_pid"
    fi
    if [[ -n ${perf_pid:-} ]] && kill -0 "$perf_pid" 2>/dev/null; then
        kill -INT "$perf_pid"
        wait "$perf_pid"
    fi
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
"$common_dir/nic.sh" prepare "$state_dir"
make -C "$baseline_dir" all

BENCHMARK="$benchmark" VARIANT="$variant" BENCH_GENERATOR=raw-af-packet-correctness-probe \
BENCH_DURATION_SECONDS="$duration" python3 "$common_dir/metadata.py" \
    --output "$output/metadata.json" --benchmark "$benchmark" --variant "$variant" \
    --frame-size "$frame_size" --run 1
"$common_dir/counters.sh" --output "$output/raw/nic-before.json" \
    --interfaces "$DUT_AF_XDP" "$GEN_AF_XDP"

"$baseline_dir/loader" --interface "$DUT_AF_XDP" \
    --object "$baseline_dir/$object_name" \
    --stats "$output/raw/xdp-stats.json" --duration "$((duration + 2 + BENCH_RUNTIME_EXTRA))" \
    >"$output/raw/loader.log" 2>&1 &
loader_pid=$!
bench_register_pid "$state_dir" "$loader_pid" xdp-redirect-loader
"$common_dir/xdp.sh" mark-owned "$state_dir" "$DUT_AF_XDP"

attached=0
for _ in {1..50}; do
    if ! kill -0 "$loader_pid" 2>/dev/null; then
        wait "$loader_pid" || true
        cat "$output/raw/loader.log" >&2
        echo "XDP loader exited before readiness" >&2
        exit 1
    fi
    if ip -details link show dev "$DUT_AF_XDP" |
        grep -Eq 'prog/xdp|xdp id|xdpdrv|xdpgeneric|xdpoffload'; then
        attached=1
        break
    fi
    sleep 0.1
done
((attached == 1)) || { echo "XDP attach readiness timeout" >&2; exit 1; }

if [[ ${BENCH_POINT_MODE:-0} == 1 ]]; then
    bench_measure_paper_point --stop-pid "$loader_pid"
    exit 0
fi

"$common_dir/perf.sh" --output "$output/raw/perf.csv" --duration "$duration" &
perf_pid=$!
bench_register_pid "$state_dir" "$perf_pid" perf-stat

peer_mac=$(cat "/sys/class/net/$DUT_AF_XDP/address")
taskset -c "$BENCH_PROBE_CPU" python3 "$probe_path" --interface "$GEN_AF_XDP" \
    --peer-mac "$peer_mac" --output "$output/probe" --count "$packet_count" \
    --rate-pps "$rate_pps" --frame-size "$frame_size" --path-id 1 \
    --timeout 3 >"$output/raw/probe.log"

wait "$perf_pid"
perf_pid=
wait "$loader_pid"
loader_pid=

"$common_dir/counters.sh" --output "$output/raw/nic-after.json" \
    --interfaces "$DUT_AF_XDP" "$GEN_AF_XDP"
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
    --rx-interface "$DUT_AF_XDP" --duration "$duration" \
    --offered-packets "$packet_count" --received-packets "$received" \
    --latency "$output/raw/latency.json" \
    --validation "$output/probe/validation.json" --output "$output/results.csv"

python3 - "$output/raw/xdp-stats.json" "$output/raw/nic-before.json" \
    "$output/raw/nic-after.json" "$output/probe/validation.json" \
    "$output/action-summary.json" "$DUT_AF_XDP" "$BENCH_LOSS_THRESHOLD_PCT" "$variant" <<'PY'
import json
import pathlib
import sys

stats_path, before_path, after_path, validation_path, output_path, iface, threshold, variant = sys.argv[1:]
load = lambda path: json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
stats = load(stats_path)
before = load(before_path)["interfaces"][iface]["sysfs"]
after = load(after_path)["interfaces"][iface]["sysfs"]
before_hw = load(before_path)["interfaces"][iface]["ethtool"].get("statistics", {})
after_hw = load(after_path)["interfaces"][iface]["ethtool"].get("statistics", {})
validation = load(validation_path)
rx = stats["rx_packets"]
requests = stats["action_requests"]
helper_failures = stats["action_failures"]
success = validation["valid_packets"]
rx_tx_loss_pct = max(0, rx - success) * 100 / rx if rx else 100.0
expected = validation["expected_packets"]
loss_pct = (expected - success) * 100 / expected
summary = {
    "variant": variant,
    "benchmark_rx_packets": rx,
    "action_requests": requests,
    "action_success": success,
    "action_failures": expected - success + helper_failures,
    "helper_failures": helper_failures,
    "dut_sysfs_rx_delta": after["rx_packets"] - before["rx_packets"],
    "dut_sysfs_tx_delta": after["tx_packets"] - before["tx_packets"],
    "dut_physical_rx_delta": after_hw.get("rx_packets_phy", 0) - before_hw.get("rx_packets_phy", 0),
    "dut_physical_tx_delta": after_hw.get("tx_packets_phy", 0) - before_hw.get("tx_packets_phy", 0),
    "loss_pct": loss_pct,
    "rx_tx_loss_pct": rx_tx_loss_pct,
    "loss_threshold_pct": float(threshold),
    "sequence_validation_pass": validation["passed"],
}
pathlib.Path(output_path).write_text(
    json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8"
)
if not validation["passed"] or helper_failures or rx < expected or requests < expected:
    raise SystemExit(f"{variant} correctness counters failed")
if rx_tx_loss_pct > float(threshold):
    raise SystemExit(f"RX/TX mismatch {rx_tx_loss_pct}% exceeds threshold {threshold}%")
if loss_pct > float(threshold):
    raise SystemExit(f"loss {loss_pct}% exceeds threshold {threshold}%")
PY

"$common_dir/xdp.sh" assert-clean "$state_dir"
echo "$benchmark $variant PASS: $output"
