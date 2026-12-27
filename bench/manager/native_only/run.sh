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
native_nfs=${BENCH_NATIVE_NFS:-1}
case $native_nfs in
    1) native_lcores=24,27; manager_core=27 ;;
    2) native_lcores=24-28; manager_core=28 ;;
    [3-8])
        native_lcores=${BENCH_DUT_LCORES:?long chains need an explicit enabled core list}
        manager_core=${BENCH_MANAGER_CORE:?long chains need a dedicated manager core}
        : "${BENCH_NATIVE_NF_CORES:?long chains need explicit NF cores}"
        ;;
    *) echo "BENCH_NATIVE_NFS must be 1..8" >&2; exit 64 ;;
esac
native_chain=simple_forward
for ((stage=1; stage<native_nfs; stage++)); do native_chain+=,simple_forward; done
native_lcores=${BENCH_DUT_LCORES:-$native_lcores}
manager_core=${BENCH_MANAGER_CORE:-$manager_core}
export BENCH_NATIVE_NFS="$native_nfs" BENCH_CHAIN_LENGTH="$native_nfs"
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

output=${output:-"$repo_dir/bench/results/b2-native-$(date -u +%Y%m%dT%H%M%SZ)"}
output=$(realpath -m "$output")
state_dir="$output/raw/state"
manager=${BENCH_NATIVE_MANAGER:-${BENCH_MANAGER_BINARY:-"$repo_dir/onvm/onvm_mgr/build/onvm_mgr_combined"}}
bpf_obj=${BENCH_BPF_OBJECT:-"$repo_dir/onvm/onvm_mgr/afxdp/af_xdp_kern.o"}
bench_validate_state_dir "$state_dir"
mkdir -p "$state_dir" "$output/raw" "$output/probe"

[[ -x $manager ]] || {
    echo "missing release manager; run $script_dir/build.sh as the repository user" >&2
    exit 1
}
grep -Fqx 'AFXDP_BUILD_MODE=release' < <(strings "$manager") || {
    echo "native-only benchmark refuses a validation manager build" >&2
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
"$common_dir/nic.sh" prepare "$state_dir"

BENCHMARK=b2-native VARIANT=combined_manager_native_only \
BENCH_GENERATOR=raw-af-packet-correctness-probe \
BENCH_DURATION_SECONDS="$duration" python3 "$common_dir/metadata.py" \
    --output "$output/metadata.json" --benchmark b2-native \
    --variant combined_manager_native_only --frame-size "$frame_size" --run 1
"$common_dir/counters.sh" --output "$output/raw/nic-before.json" \
    --interfaces "$DUT_AF_XDP" "$GEN_AF_XDP"

# Model test T1 (opt-in): BENCH_NF_SPIN_NS=W makes the native NF at 0-based
# chain position BENCH_NF_SPIN_INDEX busy-wait W ns per packet. Unset: the
# manager sees no spin variable at all (inherited ones are removed).
nf_spin_env=(-u AFXDP_NF_SPIN_NS -u AFXDP_NF_SPIN_INDEX)
if [[ -n ${BENCH_NF_SPIN_NS:-} ]]; then
    [[ $BENCH_NF_SPIN_NS =~ ^[0-9]+$ && ${BENCH_NF_SPIN_INDEX:-} =~ ^[0-9]+$ ]] || {
        echo "BENCH_NF_SPIN_NS needs integer BENCH_NF_SPIN_NS and BENCH_NF_SPIN_INDEX" >&2
        exit 64
    }
    nf_spin_env=(AFXDP_NF_SPIN_NS="$BENCH_NF_SPIN_NS" AFXDP_NF_SPIN_INDEX="$BENCH_NF_SPIN_INDEX")
fi
file_prefix="b2_native_$(basename "$output" | tr -c '[:alnum:]' '_')"
ulimit -l unlimited
env "${nf_spin_env[@]}" AFXDP_HUGE_DIR="$state_dir/hugetlbfs" \
    AFXDP_PROFILE_INGRESS_DIR="$output/raw" \
    AFXDP_FILE_PREFIX="$file_prefix" AFXDP_CROSSCHAIN_MODE=off \
    AFXDP_MANAGER_CORE="$manager_core" AFXDP_NATIVE_NF_CORES="${BENCH_NATIVE_NF_CORES:-26,27}" \
    AFXDP_PORT0_RX_CORE="${BENCH_PORT0_RX_CORE:-}" AFXDP_PORT0_TX_CORE="${BENCH_PORT0_TX_CORE:-}" \
    stdbuf -oL -eL "$manager" -l "$native_lcores" -n 4 --master-lcore "${BENCH_EAL_MASTER_CORE:-$manager_core}" \
    --huge-dir="$state_dir/hugetlbfs" --file-prefix="$file_prefix" -- \
    -d "$DUT_AF_XDP" -Q 0 -N -z \
    -f "$bpf_obj" -P "${BENCH_XDP_PROG:-xdp_sock_prog}" \
    -C "$native_chain" --bench-native-only -v -t "$((duration + 6 + BENCH_RUNTIME_EXTRA))" \
    >"$output/raw/manager.log" 2>&1 &
app_pid=$!
manager_pid=$app_pid
printf '%s\n' "$manager_pid" >"$output/raw/manager.pid"
bench_register_pid "$state_dir" "$app_pid" b2-native-manager

ready=0
for _ in {1..150}; do
    if ! kill -0 "$app_pid" 2>/dev/null; then
        wait "$app_pid" || true
        cat "$output/raw/manager.log" >&2
        echo "native-only manager exited before readiness" >&2
        exit 1
    fi
    if grep -Fq '"native_only_audit":true' "$output/raw/manager.log"; then
        ready=1
        break
    fi
    sleep 0.1
done
((ready == 1)) || { echo "native-only manager readiness timeout" >&2; exit 1; }
"$common_dir/xdp.sh" mark-owned "$state_dir" "$DUT_AF_XDP"
ps -e -o pid=,ppid=,comm=,args= >"$output/raw/processes-ready.txt"

if [[ ${BENCH_POINT_MODE:-0} == 1 ]]; then
    bench_measure_paper_point --stop-pid "$app_pid"
    exit 0
fi

"$common_dir/perf.sh" --output "$output/raw/perf.csv" --duration "$duration" &
perf_pid=$!
bench_register_pid "$state_dir" "$perf_pid" perf-stat

peer_mac=$(cat "/sys/class/net/$DUT_AF_XDP/address")
taskset -c "$BENCH_PROBE_CPU" python3 "$probe" --interface "$GEN_AF_XDP" --peer-mac "$peer_mac" \
    --output "$output/probe" --count "$packet_count" --rate-pps "$rate_pps" \
    --frame-size "$frame_size" --path-id 3 --expected-hops "$native_nfs" --timeout 3 \
    >"$output/raw/probe.log"
ps -e -o pid=,ppid=,comm=,args= >"$output/raw/processes-after-traffic.txt"

wait "$perf_pid"
perf_pid=
if ! wait "$app_pid"; then
    cat "$output/raw/manager.log" >&2
    echo "native-only manager failed" >&2
    exit 1
fi
app_pid=

"$common_dir/counters.sh" --output "$output/raw/nic-after.json" \
    --interfaces "$DUT_AF_XDP" "$GEN_AF_XDP"
"$common_dir/latency.sh" "$output/probe/latency-us.txt" \
    "$output/raw/latency.json"

python3 "$script_dir/audit.py" --log "$output/raw/manager.log" \
    --validation "$output/probe/validation.json" --manager-pid "$manager_pid" \
    --process-snapshot "$output/raw/processes-ready.txt" \
    --process-snapshot "$output/raw/processes-after-traffic.txt" \
    --expected-native-nfs "$native_nfs" --output "$output/native-only-summary.json"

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
    --validation "$output/probe/validation.json" --output "$output/b2-native.csv"

"$common_dir/xdp.sh" assert-clean "$state_dir"
echo "B2 native-only PASS: $output"
