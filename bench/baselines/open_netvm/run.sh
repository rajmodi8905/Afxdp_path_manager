#!/usr/bin/env bash
set -euo pipefail

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../../.." && pwd)
common_dir="$repo_dir/bench/common"
probe="$repo_dir/bench/baselines/xdp_redirect/probe.py"
build_root=${OPEN_NETVM_BUILD_ROOT:-"$repo_dir/bench/.build/open_netvm"}
upstream="$build_root/upstream"
manifest="$build_root/build-manifest.json"
manager="$upstream/onvm/onvm_mgr/build/onvm_mgr"
nf="$script_dir/build/amma_onvm_l2fwd"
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

for artifact in "$manager" "$nf" "$manifest"; do
    [[ -x $artifact || -r $artifact ]] || {
        echo "missing OpenNetVM artifact: $artifact; run setup.sh as the repository user" >&2
        exit 1
    }
done
[[ -z $(git -C "$upstream" status --porcelain) ]] || {
    echo "refusing dirty upstream OpenNetVM source tree" >&2; exit 1;
}
[[ -z $(git -C "$upstream/dpdk" status --porcelain) ]] || {
    echo "refusing dirty upstream DPDK source tree" >&2; exit 1;
}
default_iface=$(ip route show default | awk '{for(i=1;i<=NF;i++) if($i=="dev"){print $(i+1); exit}}')
case $default_iface in
    "$DUT_AF_XDP"|"$DUT_DPDK"|"$GEN_AF_XDP"|"$GEN_DPDK")
        echo "refusing benchmark interface used by the default route: $default_iface" >&2
        exit 1
        ;;
esac
output=${output:-"$repo_dir/bench/results/b3-open-netvm-$(date -u +%Y%m%dT%H%M%SZ)"}
output=$(realpath -m "$output")
state_dir="$output/raw/state"
bench_validate_state_dir "$state_dir"
mkdir -p "$state_dir" "$output/raw/nf1" "$output/raw/nf2" "$output/probe"
cp "$manifest" "$output/raw/build-manifest.json"

manager_pid=
nf1_pid=
nf2_pid=
perf_pid=
stop_pid() {
    local pid=${1:-}
    [[ -n $pid ]] || return 0
    kill -0 "$pid" 2>/dev/null || { wait "$pid" 2>/dev/null || true; return 0; }
    kill -INT "$pid" 2>/dev/null || true
    for _ in {1..100}; do
        kill -0 "$pid" 2>/dev/null || break
        sleep 0.05
    done
    if kill -0 "$pid" 2>/dev/null; then
        kill -TERM "$pid" 2>/dev/null || true
    fi
    wait "$pid" 2>/dev/null || true
}
cleanup() {
    local status=$?
    trap - EXIT INT TERM
    set +e
    stop_pid "${perf_pid:-}"
    stop_pid "${nf1_pid:-}"
    stop_pid "${nf2_pid:-}"
    stop_pid "${manager_pid:-}"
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
if ((current_channels != BENCH_QUEUE_COUNT)); then
    ethtool -L "$DUT_DPDK" combined "$BENCH_QUEUE_COUNT"
fi

BENCHMARK=b3-open-netvm VARIANT=upstream_open_netvm \
BENCH_GENERATOR=raw-af-packet-correctness-probe \
BENCH_DURATION_SECONDS="$duration" python3 "$common_dir/metadata.py" \
    --output "$output/metadata.json" --benchmark b3-open-netvm \
    --variant upstream_open_netvm --frame-size "$frame_size" --run 1
"$common_dir/counters.sh" --output "$output/raw/nic-before.json" \
    --interfaces "$DUT_DPDK" "$GEN_DPDK"
ip route show default >"$output/raw/default-route-before.txt"

file_prefix="b3_original_$(basename "$output" | tr -c '[:alnum:]' '_')"
huge_dir="$state_dir/hugetlbfs"
ulimit -l unlimited
manager_cores=27-29
manager_master=27
if [[ ${BENCH_CAPACITY_MODE:-0} == 1 ]]; then manager_cores=24-29; manager_master=24; fi
stdbuf -oL -eL "$manager" -l "$manager_cores" -n 4 --master-lcore "$manager_master" \
    -w "$DUT_DPDK_PCI" --proc-type=primary --file-prefix="$file_prefix" \
    --huge-dir="$huge_dir" --socket-mem=0,0,0,1024 \
    --base-virtaddr=0x7f000000000 -- \
    -p 1 -n 0xC0000000 -s stdout -z 1 -v 3 \
    >"$output/raw/manager.log" 2>&1 &
manager_pid=$!
bench_register_pid "$state_dir" "$manager_pid" pristine-open-netvm-manager

ready=0
for _ in {1..300}; do
    if ! kill -0 "$manager_pid" 2>/dev/null; then
        wait "$manager_pid" || true
        cat "$output/raw/manager.log" >&2
        echo "pristine OpenNetVM manager exited before readiness" >&2
        exit 1
    fi
    if grep -Fq 'Finished Process Init.' "$output/raw/manager.log"; then
        ready=1
        break
    fi
    sleep 0.1
done
((ready == 1)) || { echo "pristine OpenNetVM manager readiness timeout" >&2; exit 1; }

(
    cd "$output/raw/nf2"
    exec stdbuf -oL -eL "$nf" -l 31 -n 4 -w "$DUT_DPDK_PCI" \
        --proc-type=secondary --file-prefix="$file_prefix" --huge-dir="$huge_dir" \
        --base-virtaddr=0x7f000000000 -- -r 2 -n 2 -m -- --out-port 0
) >"$output/raw/nf2.log" 2>&1 &
nf2_pid=$!
bench_register_pid "$state_dir" "$nf2_pid" pristine-open-netvm-nf2
(
    cd "$output/raw/nf1"
    exec stdbuf -oL -eL "$nf" -l 30 -n 4 -w "$DUT_DPDK_PCI" \
        --proc-type=secondary --file-prefix="$file_prefix" --huge-dir="$huge_dir" \
        --base-virtaddr=0x7f000000000 -- -r 1 -n 1 -m -- --next-service 2
) >"$output/raw/nf1.log" 2>&1 &
nf1_pid=$!
bench_register_pid "$state_dir" "$nf1_pid" pristine-open-netvm-nf1

for spec in "$nf1_pid:$output/raw/nf1.log" "$nf2_pid:$output/raw/nf2.log"; do
    pid=${spec%%:*}
    log=${spec#*:}
    ready=0
    for _ in {1..300}; do
        if ! kill -0 "$pid" 2>/dev/null; then
            wait "$pid" || true
            cat "$log" >&2
            echo "pristine OpenNetVM NF exited before readiness" >&2
            exit 1
        fi
        if grep -Fq 'Finished Process Init.' "$log"; then
            ready=1
            break
        fi
        sleep 0.1
    done
    ((ready == 1)) || { echo "pristine OpenNetVM NF readiness timeout: $log" >&2; exit 1; }
done

# NF-local readiness precedes the manager's service-map update. Do not offer
# traffic until the primary has reported both services in its own stats stream.
services_ready=0
for _ in {1..50}; do
    if ! kill -0 "$manager_pid" 2>/dev/null; then
        echo "pristine OpenNetVM manager exited during NF registration" >&2
        exit 1
    fi
    if grep -Eq ',amma_l2fwd,[0-9]+,1,' "$output/raw/manager.log" &&
       grep -Eq ',amma_l2fwd,[0-9]+,2,' "$output/raw/manager.log"; then
        services_ready=1
        break
    fi
    sleep 0.1
done
((services_ready == 1)) || {
    echo "manager did not publish both OpenNetVM services" >&2
    exit 1
}

ip -details link show dev "$DUT_AF_XDP" >"$output/raw/port0-link-during.txt"
ip -details link show dev "$DUT_DPDK" >"$output/raw/port1-link-during.txt"
"$common_dir/xdp.sh" assert-clean "$state_dir"
ps -e -o pid=,ppid=,comm=,args= >"$output/raw/processes-ready.txt"

if [[ ${BENCH_POINT_MODE:-0} == 1 ]]; then
    bench_measure_paper_point --stop-pid "$nf1_pid" --stop-pid "$nf2_pid" --stop-pid "$manager_pid"
    exit 0
fi

"$common_dir/perf.sh" --output "$output/raw/perf.csv" --duration "$duration" &
perf_pid=$!
bench_register_pid "$state_dir" "$perf_pid" perf-stat

peer_mac=$(cat "/sys/class/net/$DUT_DPDK/address")
taskset -c "$BENCH_PROBE_CPU" python3 "$probe" --interface "$GEN_DPDK" --peer-mac "$peer_mac" \
    --output "$output/probe" --count "$packet_count" --rate-pps "$rate_pps" \
    --frame-size "$frame_size" --path-id 8 --expected-hops 2 --timeout 3 \
    >"$output/raw/probe.log"
ps -e -o pid=,ppid=,comm=,args= >"$output/raw/processes-after-traffic.txt"

wait "$perf_pid"
perf_pid=

manager_counters_ready=0
for _ in {1..30}; do
    if awk -F, -v expected="$packet_count" '
        $2 == "amma_l2fwd" && $4 == 1 { service1 = $9 }
        $2 == "amma_l2fwd" && $4 == 2 { service2 = $9 }
        END { exit !(service1 >= expected && service2 >= expected) }
    ' "$output/raw/manager.log"; then
        manager_counters_ready=1
        break
    fi
    sleep 0.1
done
((manager_counters_ready == 1)) || {
    echo "manager counters did not publish every offered packet" >&2
    exit 1
}

stop_pid "$nf1_pid"; nf1_pid=
stop_pid "$nf2_pid"; nf2_pid=
stop_pid "$manager_pid"; manager_pid=

"$common_dir/counters.sh" --output "$output/raw/nic-after.json" \
    --interfaces "$DUT_DPDK" "$GEN_DPDK"
"$common_dir/latency.sh" "$output/probe/latency-us.txt" \
    "$output/raw/latency.json"
ip route show default >"$output/raw/default-route-after.txt"
[[ -z $(git -C "$upstream" status --porcelain) ]] || {
    echo "OpenNetVM source tree became dirty during the run" >&2; exit 1;
}
[[ -z $(git -C "$upstream/dpdk" status --porcelain) ]] || {
    echo "DPDK source tree became dirty during the run" >&2; exit 1;
}
{
    printf 'open_netvm_head=%s\n' "$(git -C "$upstream" rev-parse HEAD)"
    printf 'open_netvm_status=%s\n' "$(git -C "$upstream" status --porcelain)"
    printf 'dpdk_head=%s\n' "$(git -C "$upstream/dpdk" rev-parse HEAD)"
    printf 'dpdk_status=%s\n' "$(git -C "$upstream/dpdk" status --porcelain)"
} >"$output/raw/source-status-after.txt"

python3 "$script_dir/audit.py" \
    --manifest "$output/raw/build-manifest.json" \
    --validation "$output/probe/validation.json" \
    --manager-log "$output/raw/manager.log" \
    --nf-log "$output/raw/nf1.log" \
    --nf-log "$output/raw/nf2.log" \
    --process-snapshot "$output/raw/processes-ready.txt" \
    --process-snapshot "$output/raw/processes-after-traffic.txt" \
    --expected-packets "$packet_count" \
    --route-before "$output/raw/default-route-before.txt" \
    --route-after "$output/raw/default-route-after.txt" \
    --port-link "$output/raw/port0-link-during.txt" \
    --port-link "$output/raw/port1-link-during.txt" \
    --output "$output/open-netvm-summary.json"

received=$(python3 -c \
    'import json,sys; print(json.load(open(sys.argv[1]))["valid_packets"])' \
    "$output/probe/validation.json")
python3 "$common_dir/result_writer.py" \
    --metadata "$output/metadata.json" \
    --perf "$output/raw/perf.csv" \
    --counters-before "$output/raw/nic-before.json" \
    --counters-after "$output/raw/nic-after.json" \
    --rx-interface "$DUT_DPDK" \
    --duration "$duration" \
    --offered-packets "$packet_count" \
    --received-packets "$received" \
    --latency "$output/raw/latency.json" \
    --validation "$output/probe/validation.json" \
    --output "$output/b3-open-netvm.csv"

"$common_dir/xdp.sh" assert-clean "$state_dir"
echo "B3 pristine OpenNetVM PASS: $output"
