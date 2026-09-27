#!/usr/bin/env bash
set -euo pipefail

if [[ ${EUID} -ne 0 ]]; then
    echo "This gate needs root for temporary hugepages, hugetlbfs, and XDP." >&2
    echo "Build first as the normal user, then run this script with sudo." >&2
    exit 77
fi

repo_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=../config/paper-combined.env
source "$repo_dir/config/paper-combined.env"
case $AFXDP_CROSSCHAIN_MODE in
    off|a2o|o2a|bidir) ;;
    *) echo "AFXDP_CROSSCHAIN_MODE must be off, a2o, o2a, or bidir" >&2; exit 64 ;;
esac
run_id=${RUN_ID:-$(date -u +%Y%m%dT%H%M%SZ)}
run_dir="$repo_dir/logs/stage-9/$run_id"
manager="$repo_dir/onvm/onvm_mgr/build/onvm_mgr_combined"
bpf_obj="$repo_dir/onvm/onvm_mgr/afxdp/af_xdp_kern.o"
huge_dir=$(mktemp -d /tmp/afxdp-combined-huge.XXXXXX)
hp_file="/sys/devices/system/node/node${AFXDP_NUMA_NODE}/hugepages/hugepages-2048kB/nr_hugepages"
original_hugepages=$(cat "$hp_file")
requested_hugepages=$AFXDP_HUGEPAGES_2M
if (( original_hugepages > requested_hugepages )); then
    requested_hugepages=$original_hugepages
fi
mounted=0
manager_pid=
capture_pids=()

cleanup() {
    local capture_pid
    for capture_pid in "${capture_pids[@]}"; do
        if kill -0 "$capture_pid" 2>/dev/null; then
            kill -INT "$capture_pid" 2>/dev/null || true
            wait "$capture_pid" 2>/dev/null || true
        fi
    done
    capture_pids=()
    if [[ -n ${manager_pid:-} ]] && kill -0 "$manager_pid" 2>/dev/null; then
        kill -INT "$manager_pid" 2>/dev/null || true
        wait "$manager_pid" 2>/dev/null || true
    fi
    if [[ $mounted -eq 1 ]]; then
        umount "$huge_dir" || true
    fi
    rmdir "$huge_dir" 2>/dev/null || true
    printf '%s\n' "$original_hugepages" >"$hp_file" || true
    if [[ -n ${SUDO_UID:-} && -d $run_dir ]]; then
        chown -R "$SUDO_UID:${SUDO_GID:-$SUDO_UID}" "$run_dir" || true
    fi
}
trap cleanup EXIT INT TERM

mkdir -p "$run_dir"
exec > >(tee -a "$run_dir/gate.log") 2>&1
echo "idle gate evidence: $run_dir"

for iface in "$AFXDP_PORT0" "$AFXDP_PORT1"; do
    [[ -d /sys/class/net/$iface ]] || { echo "missing $iface" >&2; exit 1; }
    [[ $(cat "/sys/class/net/$iface/operstate") == up ]] || {
        echo "$iface is not up" >&2; exit 1;
    }
    if ip -details link show dev "$iface" | grep -Eq 'prog/xdp|xdp id'; then
        echo "refusing to replace an existing XDP attachment on $iface" >&2
        exit 1
    fi
    [[ $(cat "/sys/class/net/$iface/device/numa_node") == "$AFXDP_NUMA_NODE" ]] || {
        echo "$iface is not on required NUMA node $AFXDP_NUMA_NODE" >&2
        exit 1
    }
    [[ -d /sys/class/net/$iface/queues/rx-$AFXDP_QUEUE ]] || {
        echo "$iface does not expose RX queue $AFXDP_QUEUE" >&2
        exit 1
    }
done
for iface in "$AFXDP_GENERATOR0" "$AFXDP_GENERATOR1"; do
    [[ -d /sys/class/net/$iface ]] || {
        echo "missing generator peer $iface" >&2
        exit 1
    }
done

[[ -x $manager ]] || { echo "missing manager build: $manager" >&2; exit 1; }
[[ -r $bpf_obj ]] || { echo "missing BPF object: $bpf_obj" >&2; exit 1; }
[[ -x $repo_dir/examples/simple_forward/build/simple_forward ]] || {
    echo "missing simple_forward build" >&2; exit 1;
}
[[ -x $repo_dir/examples/bridge/build/bridge ]] || {
    echo "missing bridge build" >&2; exit 1;
}
strings "$manager" | grep -F AFXDP_TEST_FAIL_UMEM_ALLOC >/dev/null || {
    echo "the server gate requires a VALIDATION=1 combined manager build" >&2
    exit 1
}

printf '%s\n' "$requested_hugepages" >"$hp_file"
actual_hugepages=$(cat "$hp_file")
if (( actual_hugepages < AFXDP_HUGEPAGES_2M )); then
    echo "requested $AFXDP_HUGEPAGES_2M hugepages, got $actual_hugepages" >&2
    exit 1
fi
mount -t hugetlbfs -o pagesize=2M none "$huge_dir"
mounted=1

export AFXDP_HUGE_DIR="$huge_dir"
export AFXDP_FILE_PREFIX="afxdp_combined_${run_id//[^[:alnum:]]/_}"
export AFXDP_CHILD_LOG_DIR="$run_dir"

capture_link_counters() {
    local label=$1
    local phase=$2
    local iface stat
    : >"$run_dir/$label.link-counters-$phase"
    for iface in "$AFXDP_PORT0" "$AFXDP_PORT1" \
                 "$AFXDP_GENERATOR0" "$AFXDP_GENERATOR1"; do
        for stat in rx_packets tx_packets multicast rx_dropped tx_dropped; do
            printf '%s.%s=%s\n' "$iface" "$stat" \
                "$(cat "/sys/class/net/$iface/statistics/$stat")" \
                >>"$run_dir/$label.link-counters-$phase"
        done
    done
}

start_packet_captures() {
    local label=$1
    local iface role
    capture_pids=()
    command -v tcpdump >/dev/null 2>&1 || {
        printf '%s\n' 'tcpdump is unavailable; packet-type diagnostics skipped' \
            >"$run_dir/$label.packet-capture-unavailable"
        return 0
    }
    for role in generator0 generator1; do
        if [[ $role == generator0 ]]; then
            iface=$AFXDP_GENERATOR0
        else
            iface=$AFXDP_GENERATOR1
        fi
        timeout --signal=INT 9 tcpdump -p -Q out -i "$iface" -nn -e -tttt \
            -s 128 -l -c 256 \
            >"$run_dir/$label.$role-outgoing.tcpdump" 2>&1 &
        capture_pids+=("$!")
    done
}

finish_packet_captures() {
    local capture_pid
    set +e
    for capture_pid in "${capture_pids[@]}"; do
        wait "$capture_pid"
    done
    set -e
    capture_pids=()
}

capture_live_state() {
    local label=$1
    local pid=$2
    local map_id
    local -a xskmap_ids=()
    ps -T -p "$pid" -o pid,tid,psr,stat,comm >"$run_dir/$label.threads"
    ps --ppid "$pid" -o pid,ppid,psr,stat,comm,args \
        >"$run_dir/$label.onvm-children"
    taskset -apc "$pid" >"$run_dir/$label.affinity" 2>&1 || true
    ip -details link show dev "$AFXDP_PORT0" >"$run_dir/$label.port0-link"
    ip -details link show dev "$AFXDP_PORT1" >"$run_dir/$label.port1-link"
    bpftool net >"$run_dir/$label.bpftool-net"
    bpftool map show >"$run_dir/$label.bpftool-maps"
    mapfile -t xskmap_ids < <(
        awk '/xskmap.*name xsks_map/ {gsub(":", "", $1); print $1}' \
            "$run_dir/$label.bpftool-maps"
    )
    (( ${#xskmap_ids[@]} >= 2 )) || {
        echo "$label: fewer than two live xsks_map instances" >&2
        return 1
    }
    : >"$run_dir/$label.xskmap-dumps"
    for map_id in "${xskmap_ids[@]}"; do
        echo "map_id=$map_id" >>"$run_dir/$label.xskmap-dumps"
        bpftool map dump id "$map_id" >>"$run_dir/$label.xskmap-dumps"
    done
    [[ $(grep -c 'key:' "$run_dir/$label.xskmap-dumps") -ge 2 ]] || {
        echo "$label: expected a queue entry in each manager XSKMAP" >&2
        return 1
    }
    grep -E 'KernelPageSize|MMUPageSize|AnonHugePages|Hugetlb' \
        "/proc/$pid/smaps" >"$run_dir/$label.smaps"
    grep -Eq 'prog/xdp|xdp id' "$run_dir/$label.port0-link" || {
        echo "$label: Port 0 has no live XDP attachment" >&2
        return 1
    }
    grep -Eq 'prog/xdp|xdp id' "$run_dir/$label.port1-link" || {
        echo "$label: Port 1 has no live XDP attachment" >&2
        return 1
    }
    grep -Fq "$AFXDP_PORT0" "$run_dir/$label.bpftool-net" || {
        echo "$label: bpftool did not report Port 0" >&2
        return 1
    }
    grep -Fq "$AFXDP_PORT1" "$run_dir/$label.bpftool-net" || {
        echo "$label: bpftool did not report Port 1" >&2
        return 1
    }
    [[ $(ps --ppid "$pid" -o pid= | wc -l) -eq 2 ]] || {
        echo "$label: expected exactly two supervised ONVM child processes" >&2
        return 1
    }
    grep -Fq -- '--proc-type=secondary' "$run_dir/$label.onvm-children" || return 1
    grep -Fq 'simple_forward' "$run_dir/$label.onvm-children" || return 1
    grep -Fq 'bridge' "$run_dir/$label.onvm-children" || return 1
}

json_number() {
    local line=$1
    local key=$2
    local value
    value=$(sed -nE "s/.*\"$key\":([0-9]+).*/\\1/p" <<<"$line")
    [[ $value =~ ^[0-9]+$ ]] || return 1
    printf '%s\n' "$value"
}

verify_idle_stats() {
    local output=$1
    local port key line value first_line last_line first_free last_free
    local base_core=${AFXDP_CORE_LIST%%-*}
    local zero_keys=(
        rx_packets rx_bytes tx_packets tx_bytes rx_dropped tx_dropped
        tx_completions fill_exhausted allocator_exhausted holder_exhausted
        mbuf_exhausted invalid_frame_returns duplicate_frame_returns
        wrong_slice_returns illegal_frame_transitions copy_rx_packets
        copy_rx_bytes copy_rx_failures copy_tx_packets copy_tx_bytes
        copy_tx_failures kernel_rx_dropped kernel_rx_invalid_descs
        kernel_tx_invalid_descs kernel_rx_ring_full
    )
    for port in port0 port1; do
        mapfile -t port_lines < <(grep -F "\"port\":\"$port\"" "$output")
        (( ${#port_lines[@]} >= 2 )) || {
            echo "idle gate has fewer than two $port statistics snapshots" >&2
            return 1
        }
        for line in "${port_lines[@]}"; do
            for key in "${zero_keys[@]}"; do
                value=$(json_number "$line" "$key") || {
                    echo "$port snapshot is missing numeric $key" >&2
                    return 1
                }
                [[ $value -eq 0 ]] || {
                    echo "$port idle $key is nonzero: $value" >&2
                    return 1
                }
            done
            value=$(json_number "$line" fill_submitted) || return 1
            (( value > 0 )) || {
                echo "$port Fill ring made no initialization progress" >&2
                return 1
            }
            value=$(json_number "$line" outstanding_tx) || return 1
            [[ $value -eq 0 ]] || return 1
            grep -Fq "\"wait_mode\":\"$mode\"" <<<"$line" || return 1
            grep -Fq '"zero_copy":true' <<<"$line" || return 1
        done
        first_line=${port_lines[0]}
        last_line=${port_lines[${#port_lines[@]}-1]}
        first_free=$(json_number "$first_line" free_frames) || return 1
        last_free=$(json_number "$last_line" free_frames) || return 1
        [[ $first_free -eq $last_free ]] || {
            echo "$port free-frame depth changed while idle: $first_free -> $last_free" >&2
            return 1
        }
    done
    grep -Fq '"native_chain":' "$output" || return 1
    grep -Fq '"native_nf":0,"ready":true,"rx_packets":0' "$output" || return 1
    grep -Fq '"onvm_ready":true,"running_nfs":2' "$output" || return 1
    grep -Eq '"onvm_nf":[0-9]+,"service":1,.*"rx_packets":0,"tx_packets":0,"rx_drops":0,"tx_drops":0' "$output" || return 1
    grep -Eq '"onvm_nf":[0-9]+,"service":2,.*"rx_packets":0,"tx_packets":0,"rx_drops":0,"tx_drops":0' "$output" || return 1
    grep -Eq "\"service\":1,\"core\":$((base_core + 6))," "$output" || return 1
    grep -Eq "\"service\":2,\"core\":$((base_core + 7))," "$output" || return 1
    for core in $(seq "$base_core" "$((base_core + 5))"); do
        grep -Fq "Thread pinned to core $core" "$output" || return 1
    done
    grep -Fq 'AF_XDP socket UMEM registration on ' "$output" || return 1
    grep -Fq 'shared (XDP_SHARED_UMEM)' "$output" || return 1
}

run_once() {
    local mode=$1
    local iteration=$2
    local label="${mode}-${iteration}"
    local poll_arg=()
    [[ $mode == poll ]] && poll_arg=(-p)
    echo "[$label] launching combined manager"
    capture_link_counters "$label" before
    start_packet_captures "$label"

    "$manager" -l "$AFXDP_CORE_LIST" -n 4 \
        "--huge-dir=$AFXDP_HUGE_DIR" \
        "--file-prefix=$AFXDP_FILE_PREFIX" \
        -- \
        -d "$AFXDP_PORT0" -D "$AFXDP_PORT1" -Q "$AFXDP_QUEUE" \
        -N -z -f "$bpf_obj" -C "$AFXDP_NATIVE_CHAIN" \
        -R "$AFXDP_READINESS_TIMEOUT" \
        -v -t 8 "${poll_arg[@]}" \
        >"$run_dir/$label.stdout" 2>"$run_dir/$label.stderr" &
    manager_pid=$!
    sleep 4
    if ! kill -0 "$manager_pid" 2>/dev/null; then
        set +e
        wait "$manager_pid"
        local early_rc=$?
        set -e
        manager_pid=
        printf '%s\n' "$early_rc" >"$run_dir/$label.exitcode"
        finish_packet_captures
        capture_link_counters "$label" after
        echo "$label manager exited before live-state capture (rc=$early_rc); see $run_dir/$label.stderr" >&2
        return 1
    fi
    capture_live_state "$label" "$manager_pid"
    set +e
    wait "$manager_pid"
    local rc=$?
    set -e
    manager_pid=
    printf '%s\n' "$rc" >"$run_dir/$label.exitcode"
    finish_packet_captures
    capture_link_counters "$label" after
    [[ $rc -eq 0 ]] || { echo "$label failed with $rc" >&2; return 1; }
    if ! verify_idle_stats "$run_dir/$label.stdout"; then
        echo "$label was not traffic-free; inspect $run_dir/$label.*.tcpdump and link-counter snapshots" >&2
        return 1
    fi
    if ip -details link show dev "$AFXDP_PORT0" | grep -Eq 'prog/xdp|xdp id' ||
       ip -details link show dev "$AFXDP_PORT1" | grep -Eq 'prog/xdp|xdp id'; then
        echo "$label leaked an XDP attachment" >&2
        return 1
    fi
    echo "[$label] PASS"
}

assert_no_xdp_leak() {
    local label=$1
    if ip -details link show dev "$AFXDP_PORT0" | grep -Eq 'prog/xdp|xdp id' ||
       ip -details link show dev "$AFXDP_PORT1" | grep -Eq 'prog/xdp|xdp id'; then
        echo "$label leaked an XDP attachment" >&2
        return 1
    fi
}

run_expected_failure() {
    local label=$1
    local expected=$2
    shift 2
    echo "[$label] running expected-failure cleanup test"
    set +e
    env "$@" "$manager" -l "$AFXDP_CORE_LIST" -n 4 \
        "--huge-dir=$AFXDP_HUGE_DIR" \
        "--file-prefix=$AFXDP_FILE_PREFIX" \
        -- -d "$AFXDP_PORT0" -D "$AFXDP_PORT1" -Q "$AFXDP_QUEUE" \
        -N -z -f "$bpf_obj" -C "$AFXDP_NATIVE_CHAIN" \
        -R "$AFXDP_READINESS_TIMEOUT" \
        -v -t 8 >"$run_dir/$label.stdout" 2>"$run_dir/$label.stderr"
    local rc=$?
    set -e
    printf '%s\n' "$rc" >"$run_dir/$label.exitcode"
    [[ $rc -ne 0 ]] || {
        echo "$label unexpectedly succeeded" >&2
        return 1
    }
    grep -Fq "$expected" "$run_dir/$label.stderr" || {
        echo "$label did not report the expected actionable error" >&2
        return 1
    }
    assert_no_xdp_leak "$label"
    echo "[$label] PASS"
}

run_startup_interrupt() {
    local label=startup-interrupt
    echo "[$label] running controlled interrupt test"
    env AFXDP_TEST_ONVM_STARTUP_DELAY_MS=5000 \
        "$manager" -l "$AFXDP_CORE_LIST" -n 4 \
        "--huge-dir=$AFXDP_HUGE_DIR" \
        "--file-prefix=$AFXDP_FILE_PREFIX" \
        -- -d "$AFXDP_PORT0" -D "$AFXDP_PORT1" -Q "$AFXDP_QUEUE" \
        -N -z -f "$bpf_obj" -C "$AFXDP_NATIVE_CHAIN" \
        -R "$AFXDP_READINESS_TIMEOUT" \
        -v -t 10 >"$run_dir/$label.stdout" 2>"$run_dir/$label.stderr" &
    manager_pid=$!
    for _ in {1..100}; do
        grep -Fq 'delaying ONVM startup' "$run_dir/$label.stderr" && break
        kill -0 "$manager_pid" 2>/dev/null || break
        sleep 0.05
    done
    grep -Fq 'delaying ONVM startup' "$run_dir/$label.stderr" || {
        echo "$label did not reach the controlled startup delay" >&2
        return 1
    }
    kill -INT "$manager_pid"
    set +e
    wait "$manager_pid"
    local rc=$?
    set -e
    manager_pid=
    printf '%s\n' "$rc" >"$run_dir/$label.exitcode"
    [[ $rc -ne 0 ]] || return 1
    grep -Fq 'ONVM startup interrupted before NF launch' \
        "$run_dir/$label.stderr" || return 1
    assert_no_xdp_leak "$label"
    echo "[$label] PASS"
}

find_service_child() {
    local parent=$1
    local service=$2
    local child cmdline
    while read -r child; do
        [[ -n $child && -r /proc/$child/cmdline ]] || continue
        cmdline=$(tr '\0' ' ' <"/proc/$child/cmdline")
        if grep -Eq -- "(^| )-r $service( |$)" <<<"$cmdline"; then
            printf '%s\n' "$child"
            return 0
        fi
    done < <(ps --ppid "$parent" -o pid=)
    return 1
}

run_nf_restart() {
    local label=nf-restart old_pid= new_pid=
    echo "[$label] running supervised NF restart test"
    "$manager" -l "$AFXDP_CORE_LIST" -n 4 \
        "--huge-dir=$AFXDP_HUGE_DIR" \
        "--file-prefix=$AFXDP_FILE_PREFIX" \
        -- -d "$AFXDP_PORT0" -D "$AFXDP_PORT1" -Q "$AFXDP_QUEUE" \
        -N -z -f "$bpf_obj" -C "$AFXDP_NATIVE_CHAIN" \
        -R "$AFXDP_READINESS_TIMEOUT" \
        -v -t 14 >"$run_dir/$label.stdout" 2>"$run_dir/$label.stderr" &
    manager_pid=$!
    sleep 3
    kill -0 "$manager_pid" 2>/dev/null || {
        echo "manager exited before the NF restart test" >&2
        return 1
    }
    for _ in {1..200}; do
        old_pid=$(find_service_child "$manager_pid" 1 || true)
        [[ -n $old_pid ]] && break
        kill -0 "$manager_pid" 2>/dev/null || break
        sleep 0.05
    done
    [[ -n $old_pid ]] || { echo "cannot find service-1 child" >&2; return 1; }
    kill -TERM "$old_pid"
    for _ in {1..200}; do
        new_pid=$(find_service_child "$manager_pid" 1 || true)
        [[ -n $new_pid && $new_pid != "$old_pid" ]] && break
        kill -0 "$manager_pid" 2>/dev/null || break
        sleep 0.05
    done
    [[ -n $new_pid && $new_pid != "$old_pid" ]] || {
        echo "service-1 child was not restarted" >&2
        return 1
    }
    set +e
    wait "$manager_pid"
    local rc=$?
    set -e
    manager_pid=
    printf '%s\n' "$rc" >"$run_dir/$label.exitcode"
    [[ $rc -eq 0 ]] || return 1
    grep -Fq 'supervised ONVM NF service 1 exited; restarting' \
        "$run_dir/$label.stderr" || return 1
    [[ $(grep -Fc 'ONVM NF READY:' "$run_dir/$label.stdout") -ge 3 ]] || {
        echo "service-1 replacement did not report READY" >&2
        return 1
    }
    assert_no_xdp_leak "$label"
    echo "[$label] PASS"
}

ethtool -i "$AFXDP_PORT0" >"$run_dir/port0-driver"
ethtool -l "$AFXDP_PORT0" >"$run_dir/port0-channels"
ethtool -i "$AFXDP_PORT1" >"$run_dir/port1-driver"
ethtool -l "$AFXDP_PORT1" >"$run_dir/port1-channels"
lscpu >"$run_dir/lscpu"
cat /proc/meminfo >"$run_dir/meminfo-before"
git -C "$repo_dir" status --short >"$run_dir/git-status"
git -C "$repo_dir" rev-parse HEAD >"$run_dir/git-revision"
{
    echo "mode=$AFXDP_CROSSCHAIN_MODE"
    echo "a2o_after_native=$AFXDP_A2O_AFTER_NATIVE"
    echo "a2o_target_service=$AFXDP_A2O_TARGET_SERVICE"
    echo "o2a_after_service=$AFXDP_O2A_AFTER_SERVICE"
    echo "o2a_target_native=$AFXDP_O2A_TARGET_NATIVE"
} >"$run_dir/crosschain-config.env"

for mode in busy poll; do
    run_once "$mode" 1
    run_once "$mode" 2
done

run_expected_failure allocation-failure \
    'validation fault: simulated UMEM allocation failure' \
    AFXDP_TEST_FAIL_UMEM_ALLOC=1
run_expected_failure map-update-failure \
    'validation fault: simulated Port 1 XSKMAP update failure' \
    AFXDP_TEST_FAIL_XSKMAP_UPDATE=port1
run_startup_interrupt
run_nf_restart

{
    echo "claim_report_version=1"
    echo "result=PASS"
    echo "traffic_sent=false"
    echo "runtime_cross_chain_handoff=$AFXDP_CROSSCHAIN_MODE"
    echo "a2o_after_native=$AFXDP_A2O_AFTER_NATIVE"
    echo "a2o_target_service=$AFXDP_A2O_TARGET_SERVICE"
    echo "o2a_after_service=$AFXDP_O2A_AFTER_SERVICE"
    echo "o2a_target_native=$AFXDP_O2A_TARGET_NATIVE"
    echo "performance_claims=not_evaluated"
    echo "topology=two_independent_external_links"
    echo "simultaneous_traffic=not_sent_by_idle_gate"
    echo "allocation_failure_cleanup=passed"
    echo "map_update_failure_cleanup=passed"
    echo "startup_interrupt_cleanup=passed"
    echo "onvm_nf_restart=passed"
} >"$run_dir/claim-report.env"

echo "combined no-traffic gate passed: $run_dir"
