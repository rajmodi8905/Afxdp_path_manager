#!/usr/bin/env bash
set -euo pipefail

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../../.." && pwd)
common_dir="$repo_dir/bench/common"
probe="$repo_dir/bench/baselines/xdp_redirect/probe.py"
build_root=${FLASH_BUILD_ROOT:-"$repo_dir/bench/.build/flash_vanilla"}
if [[ ${FLASH_BENCH_KIND:-one} == afxdp-us-fixed ]]; then
    # Separate build: benchmark patch + afxdp-us-fixes.patch (setup_afxdp_us.sh).
    build_root=${FLASH_US_BUILD_ROOT:-"$repo_dir/bench/.build/flash_afxdp_us"}
fi
# shellcheck source=../../common/lib.sh
source "$common_dir/lib.sh"
bench_load_config "$repo_dir"
bench_require_root

kind=${FLASH_BENCH_KIND:-one}
if [[ $kind == afxdp-us ]]; then
    echo "AF_XDP-US is disabled: pinned upstream experimental runtime is unstable" >&2
    exit 78
fi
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

case $kind in
    one)
        benchmark=b2-flash
        variant=flash_vanilla
        stages=1
        desired_queues=1
        path_id=5
        app_rel=examples/l2fwd/l2fwd
        worker_range=24
        ;;
    afxdp-us-fixed)
        # FLASH's own experimental userspace chain (one process, one thread and
        # one socket per stage, lockless rings) with the documented app-level
        # fixes. NOT vanilla FLASH. All flows are steered to queue 0.
        stages=${FLASH_US_STAGES:?set FLASH_US_STAGES to 2 or 4}
        [[ $stages == 2 || $stages == 4 ]] || { echo "FLASH_US_STAGES must be 2 or 4" >&2; exit 64; }
        benchmark=b2-afxdp-us-fixed-$stages
        variant=flash_afxdp_us_fixed_$stages
        desired_queues=$stages
        path_id=$((stages == 2 ? 13 : 14))
        app_rel=examples/unit-tests/userspace-chain
        # Stage threads on contiguous NUMA3 cores (userspace-chain pins thread i
        # to cpu_start+i); monitor 24, idle stats thread 25, queue IRQs on 31.
        worker_range=26-$((25 + stages))
        ;;
    afxdp-us)
        benchmark=b2-afxdp-us
        variant=af_xdp_us_stock_userspace_chain
        stages=2
        desired_queues=2
        path_id=6
        app_rel=examples/unit-tests/userspace-chain
        worker_range=24-25
        ;;
    *) echo "invalid FLASH_BENCH_KIND: $kind" >&2; exit 64 ;;
esac
stats_cpu=27
monitor_cpu=26
if [[ $kind == afxdp-us-fixed ]]; then stats_cpu=25; monitor_cpu=24; fi
if [[ ${BENCH_CAPACITY_MODE:-0} == 1 && $kind == one ]]; then
    desired_queues=$BENCH_QUEUE_COUNT
    [[ $desired_queues =~ ^[1-8]$ ]] || exit 64
    worker_range=24-31
    if ((desired_queues == 4)); then worker_range=28-31; fi
fi

output=${output:-"$repo_dir/bench/results/$benchmark-$(date -u +%Y%m%dT%H%M%SZ)"}
output=$(realpath -m "$output")
state_dir="$output/raw/state"
runtime_dir="/tmp/afxdp-bench-flash-$$"
build=$(realpath -e "$build_root/current" 2>/dev/null || true)
monitor="$build/monitor/monitor"
app="$build/$app_rel"
bench_validate_state_dir "$state_dir"
[[ -x $monitor && -x $app ]] || {
    echo "missing FLASH build; run $script_dir/setup.sh as the repository user" >&2
    exit 1
}

management_iface=$(ip -o route show default | awk 'NR==1 {for(i=1;i<=NF;i++) if($i=="dev") print $(i+1)}')
[[ -n $management_iface && $DUT_AF_XDP != "$management_iface" ]] || {
    echo "refusing to use the management/default-route interface" >&2
    exit 1
}
if ip -o addr show dev "$DUT_AF_XDP" scope global | grep -q .; then
    echo "refusing benchmark interface with a global IP address: $DUT_AF_XDP" >&2
    exit 1
fi
[[ ! -e $runtime_dir ]] || { echo "runtime directory already exists" >&2; exit 1; }
mkdir -p "$state_dir" "$output/raw" "$output/probe" "$runtime_dir"
bench_register_runtime_dir "$state_dir" "$runtime_dir"

monitor_pid=
app_pid=
perf_pid=
cleanup() {
    local status=$?
    trap - EXIT INT TERM
    set +e
    for pid in "${perf_pid:-}" "${app_pid:-}" "${monitor_pid:-}"; do
        if [[ -n $pid ]] && kill -0 "$pid" 2>/dev/null; then
            kill -INT "$pid"
            for _ in {1..50}; do
                kill -0 "$pid" 2>/dev/null || break
                sleep 0.1
            done
            kill -0 "$pid" 2>/dev/null && kill -TERM "$pid" 2>/dev/null
            wait "$pid" 2>/dev/null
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
current_channels=$(bench_current_channels "$DUT_AF_XDP")
if ((current_channels != desired_queues)); then
    ethtool -L "$DUT_AF_XDP" combined "$desired_queues"
fi

python3 - "$script_dir/amma-config.json" "$runtime_dir/amma-config.json" \
    "$DUT_AF_XDP" "$kind" <<'PY'
import json
import pathlib
import sys

source, output, interface, kind = sys.argv[1:]
import os
config = json.loads(pathlib.Path(source).read_text(encoding="utf-8"))
config["umem"][0]["ifname"] = interface
if kind == "afxdp-us":
    config["umem"][0]["mode"] = "b"
    config["umem"][0]["nf"][0]["thread"].append({"thread_id": 1, "queue": 1})
elif kind == "afxdp-us-fixed":
    # Same UMEM/ring/batch/wait settings as the one-NF reference (mode "m"),
    # one thread and socket per stage, thread i on queue i.
    stages = int(os.environ["FLASH_US_STAGES"])
    config["umem"][0]["nf"][0]["thread"] = [{"thread_id": i, "queue": i} for i in range(stages)]
elif os.environ.get('BENCH_CAPACITY_MODE')=='1':
    count=int(os.environ['BENCH_CAPACITY_QUEUES'])
    config['umem'][0]['nf'][0]['thread']=[{'thread_id':i,'queue':i} for i in range(count)]
pathlib.Path(output).write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
PY

export BENCH_QUEUE_COUNT=$desired_queues
BENCHMARK="$benchmark" VARIANT="$variant" BENCH_GENERATOR=raw-af-packet-correctness-probe \
BENCH_CHAIN_LENGTH="$stages" BENCH_POLLING_MODE=busy-wait BENCH_DURATION_SECONDS="$duration" \
python3 "$common_dir/metadata.py" --output "$output/metadata.json" \
    --benchmark "$benchmark" --variant "$variant" --frame-size "$frame_size" --run 1
cp "$build_root/build-manifest.json" "$output/raw/build-manifest.json"

python3 - "$output/raw/kernel-contract.json" "$build" <<'PY'
import json
import pathlib
import platform
import sys

output, build = sys.argv[1:]
flash_interface = pathlib.Path("/sys/kernel/flash").exists()
modules = pathlib.Path("/proc/modules").read_text(encoding="utf-8").splitlines()
flash_module = any(line.split()[0] == "flash" for line in modules if line.split())
release = platform.release()
payload = {
    "schema_version": 1,
    "kernel_release": release,
    "flash_kernel_sysfs": flash_interface,
    "flash_kernel_module_loaded": flash_module,
    "stock_kernel": not flash_interface and not flash_module,
    "flash_kernel_interface_absent": not flash_interface,
    "flash_patched_kernel_dependency_absent": not flash_interface and not flash_module,
    "kernel_routes_disabled": False,
    "build_directory": build,
}
pathlib.Path(output).write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n",
                                encoding="utf-8")
PY
python3 - "$output/raw/fairness.json" "$kind" "$desired_queues" "$worker_range" <<'PY'
import json
import os
import pathlib
import sys

output, kind, queues, workers = sys.argv[1:]
payload = {
    "schema_version": 1,
    "classification": {"one": "FLASH-vanilla", "afxdp-us-fixed": "FLASH-AF_XDP-US-patched-not-vanilla"}.get(kind, "AF_XDP-US"),
    "stock_kernel": True,
    "port": "DUT_AF_XDP",
    "queue_count": int(queues),
    "frame_size": 4096,
    "frame_count": 65536,
    "rx_ring": 8192,
    "tx_ring": 8192,
    "fill_ring": 8192,
    "completion_ring": 8192,
    "packet_batch": 256,
    "wait_mode": {"one": "busy-wait", "afxdp-us-fixed": "busy-wait-with-egress-tx-kick"}.get(kind, "busy-poll-with-tx-kick"),
    "bind_mode": "zero-copy",
    "worker_cpus": workers,
    "stats_cpu": 25 if kind == "afxdp-us-fixed" else 27,
    "manager_match": {
        "port": True, "queue": kind == "one", "frame_size": True,
        "frame_count": True, "rings": True, "packet_batch": True,
        "wait_mode": kind == "one", "bind_mode": True, "primary_worker_cpu": True,
    },
    "unavoidable_differences": [
        "FLASH allocates its memfd-backed UMEM with ordinary pages; the manager uses hugetlbfs.",
        "AF_XDP-US uses two queues and two workers and is not the primary one-NF comparison."
    ] if kind == "afxdp-us" else [
        "FLASH allocates its memfd-backed UMEM with ordinary pages; the manager uses hugetlbfs.",
        "One socket per stage on queues 0..N-1; n-tuple rules steer every flow to queue 0.",
        "Stage threads on contiguous CPUs 26.. (userspace-chain pinning); XPM uses its own role layout.",
        "Application-level fixes F1-F5 in afxdp-us-fixes.patch; this is not vanilla FLASH."
    ] if kind == "afxdp-us-fixed" else [
        "FLASH allocates its memfd-backed UMEM with ordinary pages; the manager uses hugetlbfs."
    ],
}
if os.environ.get('BENCH_CAPACITY_MODE') == '1':
    payload['comparison_policy'] = 'maximum supported resources per implementation; no matched queue-count claim'
    payload['manager_match']['queue'] = int(queues) == 1
    payload['manager_match']['primary_worker_cpu'] = workers == '24'
pathlib.Path(output).write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n",
                                encoding="utf-8")
PY

"$common_dir/counters.sh" --output "$output/raw/nic-before.json" \
    --interfaces "$DUT_AF_XDP" "$GEN_AF_XDP"

env FLASH_UDS_DIR="$runtime_dir/uds" \
    FLASH_BENCH_CONFIG="$runtime_dir/amma-config.json" \
    FLASH_BENCH_SKIP_NIC_SETUP=1 LOG_LEVEL=INFO \
    taskset -c "$monitor_cpu" stdbuf -oL -eL "$monitor" >"$output/raw/monitor.log" 2>&1 &
monitor_pid=$!
bench_register_pid "$state_dir" "$monitor_pid" flash-monitor

monitor_ready=0
for _ in {1..100}; do
    if ! kill -0 "$monitor_pid" 2>/dev/null; then
        wait "$monitor_pid" || true
        cat "$output/raw/monitor.log" >&2
        echo "FLASH monitor exited before readiness" >&2
        exit 1
    fi
    if grep -Fq 'FLASH_BENCH_READY' "$output/raw/monitor.log"; then
        monitor_ready=1
        break
    fi
    sleep 0.1
done
((monitor_ready == 1)) || { echo "FLASH monitor readiness timeout" >&2; exit 1; }

env FLASH_UDS_DIR="$runtime_dir/uds" stdbuf -oL -eL "$app" \
    -u 0 -f 0 -Q -n 2 -- -c "${worker_range%-*}" -e "${worker_range#*-}" -s "$stats_cpu" \
    >"$output/raw/app.log" 2>&1 &
app_pid=$!
bench_register_pid "$state_dir" "$app_pid" "$variant"

app_ready=0
for _ in {1..150}; do
    if ! kill -0 "$app_pid" 2>/dev/null; then
        wait "$app_pid" || true
        cat "$output/raw/app.log" >&2
        echo "FLASH application exited before readiness" >&2
        exit 1
    fi
    if grep -Eq 'Control Plane [Ss]etup [Dd]one' "$output/raw/app.log"; then
        app_ready=1
        break
    fi
    sleep 0.1
done
((app_ready == 1)) || { echo "FLASH application readiness timeout" >&2; exit 1; }
if [[ $kind == afxdp-us-fixed ]]; then
    # userspace-chain creates its owner rings (1 s each) after the control
    # plane; wait until every stage thread runs and the monitor is still alive.
    for _ in {1..150}; do
        grep -Fq "Data path threads started: $stages" "$output/raw/app.log" &&
            (($(grep -c 'SOCKET_ID:' "$output/raw/app.log") == stages)) && break
        sleep 0.1
    done
    (($(grep -c 'SOCKET_ID:' "$output/raw/app.log") == stages)) || { echo "stage threads not started" >&2; exit 1; }
    sleep 1
    for pid in "$app_pid" "$monitor_pid"; do
        kill -0 "$pid" 2>/dev/null || { cat "$output/raw/app.log" "$output/raw/monitor.log" >&2; echo "FLASH process died after data-path start" >&2; exit 1; }
    done
fi
"$common_dir/xdp.sh" mark-owned "$state_dir" "$DUT_AF_XDP"
grep -Fq 'kernel_routes=disabled' "$output/raw/monitor.log" || {
    echo "monitor did not confirm disabled FLASH kernel routing" >&2
    exit 1
}
python3 - "$output/raw/kernel-contract.json" <<'PY_KERNEL'
import json
import pathlib
import sys

path = pathlib.Path(sys.argv[1])
payload = json.loads(path.read_text(encoding="utf-8"))
payload["kernel_routes_disabled"] = True
payload["kernel_routes_evidence"] = "FLASH_BENCH_READY kernel_routes=disabled"
path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
PY_KERNEL
ps -e -o pid=,ppid=,comm=,args= >"$output/raw/processes-ready.txt"

if [[ ${BENCH_POINT_MODE:-0} == 1 ]]; then
    bench_measure_paper_point --stop-pid "$app_pid" --stop-pid "$monitor_pid"
    exit 0
fi

"$common_dir/perf.sh" --output "$output/raw/perf.csv" --duration "$duration" &
perf_pid=$!
bench_register_pid "$state_dir" "$perf_pid" perf-stat
peer_mac=$(cat "/sys/class/net/$DUT_AF_XDP/address")
taskset -c "$BENCH_PROBE_CPU" python3 "$probe" --interface "$GEN_AF_XDP" --peer-mac "$peer_mac" \
    --output "$output/probe" --count "$packet_count" --rate-pps "$rate_pps" \
    --frame-size "$frame_size" --path-id "$path_id" --expected-hops "$stages" \
    --timeout 3 >"$output/raw/probe.log"
wait "$perf_pid"
perf_pid=

kill -INT "$app_pid"
if ! wait "$app_pid"; then
    cat "$output/raw/app.log" >&2
    echo "FLASH application failed" >&2
    exit 1
fi
app_pid=
kill -INT "$monitor_pid"
if ! wait "$monitor_pid"; then
    cat "$output/raw/monitor.log" >&2
    echo "FLASH monitor failed" >&2
    exit 1
fi
monitor_pid=

"$common_dir/nic.sh" capture-after "$state_dir"
"$common_dir/counters.sh" --output "$output/raw/nic-after.json" \
    --interfaces "$DUT_AF_XDP" "$GEN_AF_XDP"
"$common_dir/latency.sh" "$output/probe/latency-us.txt" "$output/raw/latency.json"
"$script_dir/parse.sh" "$output" "$benchmark" "$variant" "$packet_count" "$duration" "$stages"
"$common_dir/xdp.sh" assert-clean "$state_dir"
echo "$benchmark $variant PASS: $output"
