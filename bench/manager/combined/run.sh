#!/usr/bin/env bash
set -euo pipefail

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../../.." && pwd)
common_dir="$repo_dir/bench/common"
probe="$repo_dir/bench/baselines/xdp_redirect/probe.py"
crosschain_audit="$repo_dir/bench/manager/crosschain/audit.py"
warmup_sender="$script_dir/warmup.py"
# shellcheck source=../../common/lib.sh
source "$common_dir/lib.sh"
bench_load_config "$repo_dir"
bench_require_root

native_nfs=${BENCH_NATIVE_NFS:-2}
onvm_nfs=${BENCH_ONVM_NFS:-2}
[[ $native_nfs =~ ^[1-8]$ && $onvm_nfs =~ ^[1-8]$ ]] || exit 64
native_chain=simple_forward
for ((stage=1; stage<native_nfs; stage++)); do native_chain+=,simple_forward; done
export BENCH_NATIVE_NFS=$native_nfs BENCH_ONVM_NFS=$onvm_nfs
if [[ ${BENCH_POINT_MODE:-0} != 1 && ( $native_nfs != 2 || $onvm_nfs != 2 ) ]]; then
    echo 'Variable chains require the sequenced point runner' >&2; exit 64
fi
output=
duration=10
warmup_seconds=5
frame_size=64
rate_pps=100
packet_count=
while (($#)); do
    case $1 in
        --output) output=${2:?missing output}; shift 2 ;;
        --duration) duration=${2:?missing duration}; shift 2 ;;
        --warmup) warmup_seconds=${2:?missing warmup}; shift 2 ;;
        --frame-size) frame_size=${2:?missing frame size}; shift 2 ;;
        --rate-pps) rate_pps=${2:?missing rate}; shift 2 ;;
        --count) packet_count=${2:?missing count}; shift 2 ;;
        -h|--help)
            echo "usage: $0 [--output DIR] [--duration SEC] [--warmup SEC] [--frame-size N] [--rate-pps N] [--count N]"
            exit 0
            ;;
        *) echo "unknown option: $1" >&2; exit 64 ;;
    esac
done

[[ $duration =~ ^[0-9]+$ && $duration -gt 0 ]] || exit 64
[[ $warmup_seconds =~ ^[0-9]+$ ]] || exit 64
[[ $frame_size =~ ^[0-9]+$ && $frame_size -ge 64 && $frame_size -le 1518 ]] || exit 64
[[ $rate_pps =~ ^[0-9]+$ && $rate_pps -gt 0 ]] || exit 64
if [[ -z $packet_count ]]; then packet_count=$((duration * rate_pps)); fi
[[ $packet_count =~ ^[0-9]+$ && $packet_count -gt 0 ]] || exit 64
(( packet_count == duration * rate_pps )) || {
    echo "count must equal duration * rate-pps for a measured B4 point" >&2
    exit 64
}

output=${output:-"$repo_dir/bench/results/b4-combined-$(date -u +%Y%m%dT%H%M%SZ)"}
output=$(realpath -m "$output")
state_dir="$output/raw/state"
manager=${BENCH_MANAGER_BINARY:-"$repo_dir/onvm/onvm_mgr/build/onvm_mgr_combined"}
bpf_obj=${BENCH_BPF_OBJECT:-"$repo_dir/onvm/onvm_mgr/afxdp/af_xdp_kern.o"}
variant=direct_internal_handoff
eal_master=23
# Crossing direction (P5). o2a (default, historical): ONVM chain first, then
# the native chain; traffic enters Port 1 (DUT_DPDK) and leaves Port 0.
# a2o: full native chain, then the full ONVM chain; traffic enters Port 0
# (DUT_AF_XDP) and leaves Port 1. off: independent chains (no crossing);
# native on Port 0 and ONVM on Port 1, each returning on its ingress port.
direction=o2a
[[ ${BENCH_ZERO_COPY_O2A:-0} == 1 ]] && direction=o2a
[[ ${BENCH_ZERO_COPY_A2O:-0} == 1 ]] && direction=a2o
[[ ${BENCH_INDEPENDENT_CHAINS:-0} == 1 ]] && direction=off
if (( ${BENCH_ZERO_COPY_O2A:-0} + ${BENCH_ZERO_COPY_A2O:-0} + ${BENCH_INDEPENDENT_CHAINS:-0} > 1 )); then
    echo "BENCH_ZERO_COPY_O2A, BENCH_ZERO_COPY_A2O and BENCH_INDEPENDENT_CHAINS are exclusive" >&2; exit 64
fi
if [[ ${BENCH_ZERO_COPY_O2A:-0} == 1 || ${BENCH_ZERO_COPY_A2O:-0} == 1 || ${BENCH_INDEPENDENT_CHAINS:-0} == 1 ]]; then
    [[ -n ${BENCH_MANAGER_BINARY:-} ]] || { echo "zero-copy measurement requires a frozen implementation binary" >&2; exit 64; }
    case $direction in
        o2a) variant=zero_copy_ipc_o2a ;;
        a2o) variant=zero_copy_ipc_a2o ;;
        off) variant=independent_concurrent ;;
    esac
    # Allocate DPDK rings on NIC-local NUMA node 3; control remains on CPU23.
    eal_master=24
fi
if [[ $direction != o2a && ${BENCH_POINT_MODE:-0} != 1 ]]; then
    echo "a2o and independent chains run only as sequenced capacity points" >&2; exit 64
fi
if [[ $direction == off && ${BENCH_CROSSING_COPY:-0} != 0 ]]; then
    echo "independent chains have no crossing to copy" >&2; exit 64
fi
# Crossing placement: each packet traverses the whole source chain, then the
# whole target chain, exactly once (as in scripts/run_manager.sh).
crossing_env=(AFXDP_CROSSCHAIN_MODE="$direction")
case $direction in
    o2a) crossing_env+=(AFXDP_O2A_AFTER_SERVICE="$onvm_nfs" AFXDP_O2A_TARGET_NATIVE=0) ;;
    a2o) crossing_env+=(AFXDP_A2O_AFTER_NATIVE="$((native_nfs-1))" AFXDP_A2O_TARGET_SERVICE=1) ;;
esac
# E4 (opt-in): Linux pass-through ports for the XDP program on both ports.
pass_env=()
pass_unset=(-u AFXDP_XDP_PASS)
if [[ -n ${BENCH_XDP_PASS:-} ]]; then
    [[ $BENCH_XDP_PASS =~ ^(tcp|udp):[0-9]{1,5}(,(tcp|udp):[0-9]{1,5})*$ ]] || {
        echo "invalid BENCH_XDP_PASS (tcp|udp:PORT[,...])" >&2; exit 64; }
    pass_env=(AFXDP_XDP_PASS="$BENCH_XDP_PASS"); pass_unset=()
fi
# E5 (opt-in, BENCH_E5_REAL_NFS=1): the unmodified upstream openNetVM
# payload_scan and aes_encrypt replace the two stock ONVM forwarders and
# IPv4/UDP correctness traffic replaces the benchmark probe; see
# examples/upstream/README.md. Unset, nothing below changes.
e5=${BENCH_E5_REAL_NFS:-0}
e5_generator=
[[ $e5 == 0 || $e5 == 1 ]] || exit 64
e5_throughput=${BENCH_E5_THROUGHPUT:-0}
[[ $e5_throughput == 0 || $e5_throughput == 1 ]] || exit 64
if [[ $e5_throughput == 1 ]]; then
    # P5 E5 at throughput: the same upstream ONVM NFs in a measured capacity
    # point, feeding native flow_monitor NFs.
    [[ $e5 == 1 && ${BENCH_POINT_MODE:-0} == 1 && $direction == o2a && $onvm_nfs == 2 ]] || {
        echo 'BENCH_E5_THROUGHPUT needs BENCH_E5_REAL_NFS=1, point mode, o2a and two ONVM NFs' >&2; exit 64; }
    native_chain=flow_monitor
    for ((stage=1; stage<native_nfs; stage++)); do native_chain+=,flow_monitor; done
fi
if [[ $e5 == 1 ]]; then
    [[ ( ${BENCH_POINT_MODE:-0} != 1 || $e5_throughput == 1 ) && $onvm_nfs == 2 ]] || {
        echo 'E5 uses the two-ONVM-NF correctness runner' >&2; exit 64; }
    e5_check="$script_dir/e5_check.py"
    e5_nfs="$repo_dir/examples/upstream"
    e5_signature=${BENCH_E5_SIGNATURE:-E5-BLOCK}
    # Printable ASCII only. The range must be read in the C locale: under en_IN/en_US.UTF-8
    # (systemd services inherit the system locale) bash's [!-~] does not match letters.
    LC_ALL=C bash -c '[[ $1 =~ ^[!-~]{1,23}$ ]]' _ "$e5_signature" \
        || { echo 'invalid BENCH_E5_SIGNATURE' >&2; exit 64; }
    if [[ $e5_throughput == 1 ]]; then variant=e5_throughput_o2a; else variant+=_e5_upstream_nfs; fi
    e5_generator=e5-af-packet-ipv4-udp-probe
    # The second NF is aes_encrypt, or nf_router for a chain without an expensive NF.
    e5_second=${BENCH_E5_SECOND_NF:-aes_encrypt}
    case $e5_second in
        aes_encrypt) e5_second_args="-d 3" ;;
        nf_router) [[ $e5_throughput == 1 ]] || { echo 'nf_router needs BENCH_E5_THROUGHPUT=1' >&2; exit 64; }
                   e5_second_args="-f $e5_nfs/nf_router/route.conf" ;;
        *) echo 'BENCH_E5_SECOND_NF must be aes_encrypt or nf_router' >&2; exit 64 ;;
    esac
    export AFXDP_ONVM_NF_BINARIES="1=$e5_nfs/payload_scan/payload_scan.sh,2=$e5_nfs/$e5_second/$e5_second.sh"
    # The manager passes -d only to non-last stages; the o2a crossing
    # overrides the last stage's TONF target.
    export AFXDP_ONVM_NF_ARGS_1="-i -s $e5_signature" AFXDP_ONVM_NF_ARGS_2="$e5_second_args"
fi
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
if [[ $e5 == 1 ]]; then
    for artifact in "$e5_nfs/payload_scan/build/payload_scan" \
                    "$e5_nfs/$e5_second/build/$e5_second"; do
        [[ -x $artifact ]] || {
            echo "missing E5 NF: $artifact; build examples/upstream as the repository user" >&2
            exit 1
        }
    done
fi
grep -Fqx 'AFXDP_BUILD_MODE=release' < <(strings "$manager") || {
    echo "B4 combined benchmark refuses a validation manager build" >&2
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

BENCHMARK=b4-combined VARIANT="$variant" \
BENCH_GENERATOR="${e5_generator:-raw-af-packet-cross-port-correctness-probe}" \
BENCH_CHAIN_LENGTH="$((native_nfs+onvm_nfs))" BENCH_DURATION_SECONDS="$duration" \
BENCH_WARMUP_SECONDS="$warmup_seconds" BENCH_POLLING_MODE=busy-wait \
python3 "$common_dir/metadata.py" \
    --output "$output/metadata.json" --benchmark b4-combined \
    --variant "$variant" --frame-size "$frame_size" --run 1
"$common_dir/counters.sh" --output "$output/raw/nic-before.json" \
    --interfaces "$DUT_AF_XDP" "$DUT_DPDK" "$GEN_AF_XDP" "$GEN_DPDK"
ip route show default >"$output/raw/default-route-before.txt"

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
file_prefix="b4_combined_$(basename "$output" | tr -c '[:alnum:]' '_')"
ulimit -l unlimited
# env options (-u) must come before any NAME=VALUE operand.
env "${pass_unset[@]}" "${nf_spin_env[@]}" AFXDP_HUGE_DIR="$state_dir/hugetlbfs" \
    AFXDP_PROFILE_INGRESS_DIR="$output/raw" \
    AFXDP_FILE_PREFIX="$file_prefix" AFXDP_CHILD_LOG_DIR="$output/raw" \
    "${crossing_env[@]}" "${pass_env[@]}" AFXDP_CROSSING_COPY="${BENCH_CROSSING_COPY:-0}" \
    AFXDP_NEED_WAKEUP="${BENCH_NEED_WAKEUP:-0}" \
    AFXDP_MANAGER_CORE="${BENCH_MANAGER_CORE:-23}" \
    AFXDP_PORT0_RX_CORE="${BENCH_PORT0_RX_CORE:-}" AFXDP_PORT0_TX_CORE="${BENCH_PORT0_TX_CORE:-}" \
    AFXDP_PORT1_RX_CORE="${BENCH_PORT1_RX_CORE:-}" AFXDP_PORT1_TX_CORE="${BENCH_PORT1_TX_CORE:-}" \
    AFXDP_NATIVE_NF_CORES="${BENCH_NATIVE_NF_CORES:-26,27}" AFXDP_ONVM_NF_CORES="${BENCH_ONVM_NF_CORES:-30,31}" \
    stdbuf -oL -eL "$manager" -l "${BENCH_DUT_LCORES:-23-31}" -n 4 --master-lcore "${BENCH_EAL_MASTER_CORE:-$eal_master}" \
    --huge-dir="$state_dir/hugetlbfs" --file-prefix="$file_prefix" -- \
    -d "$DUT_AF_XDP" -D "$DUT_DPDK" -Q 0 -N -z -f "$bpf_obj" -P "${BENCH_XDP_PROG:-xdp_sock_prog}" \
    -C "$native_chain" -L "$onvm_nfs" -R 10 -v \
    -t "$((warmup_seconds + duration + 10 + BENCH_RUNTIME_EXTRA))" \
    >"$output/raw/manager.log" 2>&1 &
app_pid=$!
manager_pid=$app_pid
printf '%s\n' "$manager_pid" >"$output/raw/manager.pid"
bench_register_pid "$state_dir" "$app_pid" b4-combined-manager

ready=0
for _ in {1..300}; do
    if ! kill -0 "$app_pid" 2>/dev/null; then
        wait "$app_pid" || true
        cat "$output/raw/manager.log" >&2
        echo "cross-chain manager exited before readiness" >&2
        exit 1
    fi
    if [[ $direction == off ]]; then
        # No crossing: ready once every ONVM NF reported READY.
        if (( $(grep -c 'ONVM NF READY: instance=' "$output/raw/manager.log" || true) >= onvm_nfs )); then
            ready=1
            break
        fi
    elif grep -Fq "Cross-chain IPC ready: mode=$direction" "$output/raw/manager.log"; then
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

if [[ ${BENCH_POINT_MODE:-0} == 1 ]]; then
    case $variant in
        zero_copy_ipc_o2a|zero_copy_ipc_a2o|e5_throughput_o2a) ;;
        independent_concurrent)
            # Two generators at once: one per chain (bench/p5/concurrent_point.py).
            python3 "$repo_dir/bench/p5/concurrent_point.py" --output "$output" \
                --duration "$duration" --frame-size "$frame_size" --rate-pps "$rate_pps" \
                --stop-pid "$app_pid"
            exit 0 ;;
        *) echo "only the explicitly selected zero-copy IPC variants support capacity points" >&2; exit 64 ;;
    esac
    bench_measure_paper_point --stop-pid "$app_pid"
    exit 0
fi

ingress_mac=$(cat "/sys/class/net/$DUT_DPDK/address")
egress_generator_mac=$(cat "/sys/class/net/$GEN_AF_XDP/address")
if [[ $e5 == 1 ]]; then
    e5_status=0
    python3 "$e5_check" probe --interface "$GEN_DPDK" \
        --receive-interface "$GEN_AF_XDP" --source-mac "$egress_generator_mac" \
        --peer-mac "$ingress_mac" --output "$output/e5" \
        --count "$packet_count" --rate-pps "$rate_pps" --frame-size "$frame_size" \
        --signature "$e5_signature" --timeout 3 >"$output/raw/e5-probe.log" || e5_status=1
    ps -e -o pid=,ppid=,comm=,args= >"$output/raw/processes-after-traffic.txt"
    if ! wait "$app_pid"; then
        cat "$output/raw/manager.log" >&2
        echo "cross-chain manager failed" >&2
        exit 1
    fi
    app_pid=
    python3 "$e5_check" audit --probe-dir "$output/e5" \
        --manager-log "$output/raw/manager.log" \
        --expect-binary "1=$e5_nfs/payload_scan/payload_scan.sh" \
        --expect-binary "2=$e5_nfs/aes_encrypt/aes_encrypt.sh" \
        --output "$output/e5-summary.json" || e5_status=1
    "$common_dir/xdp.sh" assert-clean "$state_dir"
    ((e5_status == 0)) || { echo "E5 upstream-NF correctness FAIL: $output" >&2; exit 1; }
    echo "E5 upstream-NF chain PASS: $output"
    exit 0
fi
if (( warmup_seconds > 0 )); then
    python3 "$warmup_sender" --interface "$GEN_DPDK" \
        --source-mac "$egress_generator_mac" --peer-mac "$ingress_mac" \
        --duration "$warmup_seconds" --rate-pps "$rate_pps" \
        --frame-size "$frame_size" --output "$output/raw/warmup.json" \
        >"$output/raw/warmup.log"
fi

"$common_dir/perf.sh" --output "$output/raw/perf.csv" --duration "$duration" &
perf_pid=$!
bench_register_pid "$state_dir" "$perf_pid" perf-stat

python3 "$probe" --interface "$GEN_DPDK" \
    --receive-interface "$GEN_AF_XDP" --source-mac "$egress_generator_mac" \
    --peer-mac "$ingress_mac" --output "$output/probe" \
    --count "$packet_count" --rate-pps "$rate_pps" --frame-size "$frame_size" \
    --path-id 4 --expected-hops 4 --timeout 3 >"$output/raw/probe.log"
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
python3 "$crosschain_audit" "${audit_args[@]}"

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
    --rx-interface "$DUT_AF_XDP" --duration "$duration" \
    --offered-packets "$packet_count" --received-packets "$received" \
    --latency "$output/raw/latency.json" \
    --validation "$output/probe/validation.json" \
    --output "$output/b4-combined.csv"

python3 "$script_dir/audit.py" \
    --crosschain-summary "$output/crosschain-summary.json" \
    --csv "$output/b4-combined.csv" --latency "$output/raw/latency.json" \
    --manager-log "$output/raw/manager.log" \
    --output "$output/combined-summary.json"

"$common_dir/xdp.sh" assert-clean "$state_dir"
echo "B4 four-NF heterogeneous chain PASS: $output"
