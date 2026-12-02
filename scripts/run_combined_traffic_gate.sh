#!/usr/bin/env bash
set -euo pipefail

if [[ ${EUID} -ne 0 ]]; then
    echo "This gate needs root for XDP, temporary addresses, and packet generation." >&2
    echo "Build as the normal user, then run this script with sudo." >&2
    exit 77
fi

repo_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=../config/paper-combined.env
source "$repo_dir/config/paper-combined.env"
case $AFXDP_CROSSCHAIN_MODE in
    off|a2o|o2a|bidir) ;;
    *) echo "AFXDP_CROSSCHAIN_MODE must be off, a2o, o2a, or bidir" >&2; exit 64 ;;
esac
native_chain_length=$((1 + $(tr -cd ',' <<<"$AFXDP_NATIVE_CHAIN" | wc -c)))
run_id=${RUN_ID:-$(date -u +%Y%m%dT%H%M%SZ)}
run_dir="$repo_dir/logs/stage-9/$run_id-traffic"
manager="$repo_dir/onvm/onvm_mgr/build/onvm_mgr_combined"
bpf_obj="$repo_dir/onvm/onvm_mgr/afxdp/af_xdp_kern.o"
huge_dir=$(mktemp -d /tmp/afxdp-combined-traffic-huge.XXXXXX)
hp_file="/sys/devices/system/node/node${AFXDP_NUMA_NODE}/hugepages/hugepages-2048kB/nr_hugepages"
original_hugepages=$(cat "$hp_file")
requested_hugepages=$AFXDP_HUGEPAGES_2M
if (( original_hugepages > requested_hugepages )); then
    requested_hugepages=$original_hugepages
fi
mounted=0
manager_pid=
generator0_address_added=0
generator1_address_added=0
pktgen_loaded_here=0
generator0_neighbor_added=0
generator1_neighbor_added=0
port0_channels_changed=0
port1_channels_changed=0
port0_original_channels=
port1_original_channels=
thread0=
thread1=

cleanup() {
    if [[ -n ${manager_pid:-} ]] && kill -0 "$manager_pid" 2>/dev/null; then
        kill -INT "$manager_pid" 2>/dev/null || true
        wait "$manager_pid" 2>/dev/null || true
    fi
    [[ -n ${thread0:-} && -w $thread0 ]] && \
        printf '%s\n' rem_device_all >"$thread0" 2>/dev/null || true
    [[ -n ${thread1:-} && -w $thread1 ]] && \
        printf '%s\n' rem_device_all >"$thread1" 2>/dev/null || true
    if [[ $pktgen_loaded_here -eq 1 ]]; then
        modprobe -r pktgen 2>/dev/null || true
    fi
    if [[ $generator0_neighbor_added -eq 1 ]]; then
        ip neighbor del "$AFXDP_TEST_IP0" dev "$AFXDP_GENERATOR0" 2>/dev/null || true
    fi
    if [[ $generator1_neighbor_added -eq 1 ]]; then
        ip neighbor del "$AFXDP_TEST_IP1" dev "$AFXDP_GENERATOR1" 2>/dev/null || true
    fi
    if [[ $generator0_address_added -eq 1 ]]; then
        ip address del "$AFXDP_GENERATOR_IP0" dev "$AFXDP_GENERATOR0" 2>/dev/null || true
    fi
    if [[ $generator1_address_added -eq 1 ]]; then
        ip address del "$AFXDP_GENERATOR_IP1" dev "$AFXDP_GENERATOR1" 2>/dev/null || true
    fi
    if [[ $port0_channels_changed -eq 1 ]]; then
        ethtool -L "$AFXDP_PORT0" combined "$port0_original_channels" 2>/dev/null || true
    fi
    if [[ $port1_channels_changed -eq 1 ]]; then
        ethtool -L "$AFXDP_PORT1" combined "$port1_original_channels" 2>/dev/null || true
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
exec > >(tee -a "$run_dir/traffic-gate.log") 2>&1
echo "traffic gate evidence: $run_dir"
{
    echo "mode=$AFXDP_CROSSCHAIN_MODE"
    echo "a2o_after_native=$AFXDP_A2O_AFTER_NATIVE"
    echo "a2o_target_service=$AFXDP_A2O_TARGET_SERVICE"
    echo "o2a_after_service=$AFXDP_O2A_AFTER_SERVICE"
    echo "o2a_target_native=$AFXDP_O2A_TARGET_NATIVE"
} >"$run_dir/crosschain-config.env"

check_interface() {
    local iface=$1
    local expected_node=$2
    [[ -d /sys/class/net/$iface ]] || { echo "missing $iface" >&2; exit 1; }
    [[ $(cat "/sys/class/net/$iface/operstate") == up ]] || {
        echo "$iface is not up" >&2
        exit 1
    }
    [[ $(cat "/sys/class/net/$iface/device/numa_node") == "$expected_node" ]] || {
        echo "$iface is not on required NUMA node $expected_node" >&2
        exit 1
    }
}

check_interface "$AFXDP_PORT0" "$AFXDP_NUMA_NODE"
check_interface "$AFXDP_PORT1" "$AFXDP_NUMA_NODE"
check_interface "$AFXDP_GENERATOR0" "$AFXDP_GENERATOR_NUMA_NODE"
check_interface "$AFXDP_GENERATOR1" "$AFXDP_GENERATOR_NUMA_NODE"

current_channels() {
    ethtool -l "$1" | awk '/Current hardware settings:/{current=1; next} current && $1 == "Combined:" {print $2; exit}'
}
port0_original_channels=$(current_channels "$AFXDP_PORT0")
port1_original_channels=$(current_channels "$AFXDP_PORT1")
[[ $port0_original_channels =~ ^[0-9]+$ ]] || { echo "cannot read $AFXDP_PORT0 channels" >&2; exit 1; }
[[ $port1_original_channels =~ ^[0-9]+$ ]] || { echo "cannot read $AFXDP_PORT1 channels" >&2; exit 1; }

for iface in "$AFXDP_PORT0" "$AFXDP_PORT1"; do
    if ip -details link show dev "$iface" | grep -Eq 'prog/xdp|xdp id'; then
        echo "refusing to replace an existing XDP attachment on $iface" >&2
        exit 1
    fi
done

# The program has one XSK at queue 0 per port. Force all test traffic to that
# queue, then restore the original channel configuration in cleanup().
if (( port0_original_channels != AFXDP_TEST_RX_CHANNELS )); then
    ethtool -L "$AFXDP_PORT0" combined "$AFXDP_TEST_RX_CHANNELS"
    port0_channels_changed=1
fi
if (( port1_original_channels != AFXDP_TEST_RX_CHANNELS )); then
    ethtool -L "$AFXDP_PORT1" combined "$AFXDP_TEST_RX_CHANNELS"
    port1_channels_changed=1
fi

[[ -x $manager ]] || { echo "missing manager build: $manager" >&2; exit 1; }
[[ -r $bpf_obj ]] || { echo "missing BPF object: $bpf_obj" >&2; exit 1; }
[[ -x $repo_dir/examples/simple_forward/build/simple_forward ]] || {
    echo "missing simple_forward build" >&2
    exit 1
}
[[ -x $repo_dir/examples/bridge/build/bridge ]] || {
    echo "missing bridge build" >&2
    exit 1
}

printf '%s\n' "$requested_hugepages" >"$hp_file"
actual_hugepages=$(cat "$hp_file")
if (( actual_hugepages < AFXDP_HUGEPAGES_2M )); then
    echo "need at least $AFXDP_HUGEPAGES_2M hugepages, got $actual_hugepages" >&2
    exit 1
fi
mount -t hugetlbfs -o pagesize=2M none "$huge_dir"
mounted=1

export AFXDP_HUGE_DIR="$huge_dir"
export AFXDP_FILE_PREFIX="afxdp_combined_traffic_${run_id//[^[:alnum:]]/_}"
export AFXDP_CHILD_LOG_DIR="$run_dir"

json_value() {
    local port=$1
    local key=$2
    local line
    # Only complete lines: the manager's buffered stdout can be mid-write.
    line=$(grep -F "\"port\":\"$port\"" "$run_dir/manager.stdout" | grep '}$' | tail -n 1)
    sed -E "s/.*\"$key\":([0-9]+).*/\\1/" <<<"$line"
}

crosschain_json() {
    grep -F '"crosschain_ready":true' "$run_dir/manager.stdout" | grep '}$' | tail -n 1
}

crosschain_value() {
    local line=$1
    local key=$2
    sed -nE "s/.*\"$key\":([0-9]+).*/\\1/p" <<<"$line"
}

nic_stat_value() {
    local file=$1
    local key=$2
    awk -F: -v wanted="$key" '
        {
            name = $1
            gsub(/[[:space:]]/, "", name)
            if (name == wanted) {
                value = $2
                gsub(/[[:space:]]/, "", value)
                print value
                exit
            }
        }
    ' "$file"
}

for pair in \
    "$AFXDP_GENERATOR0 $AFXDP_GENERATOR_IP0 generator0_address_added" \
    "$AFXDP_GENERATOR1 $AFXDP_GENERATOR_IP1 generator1_address_added"; do
    read -r iface address marker <<<"$pair"
    if ! ip -4 address show dev "$iface" | grep -Fq "${address%/*}/"; then
        ip address add "$address" dev "$iface"
        printf -v "$marker" '%s' 1
    fi
done

if ip neighbor show to "$AFXDP_TEST_IP0" dev "$AFXDP_GENERATOR0" | grep -q .; then
    echo "refusing to replace existing neighbor $AFXDP_TEST_IP0 on $AFXDP_GENERATOR0" >&2
    exit 1
fi
if ip neighbor show to "$AFXDP_TEST_IP1" dev "$AFXDP_GENERATOR1" | grep -q .; then
    echo "refusing to replace existing neighbor $AFXDP_TEST_IP1 on $AFXDP_GENERATOR1" >&2
    exit 1
fi
ip neighbor add "$AFXDP_TEST_IP0" lladdr "$(cat "/sys/class/net/$AFXDP_PORT0/address")" \
    nud permanent dev "$AFXDP_GENERATOR0"
generator0_neighbor_added=1
ip neighbor add "$AFXDP_TEST_IP1" lladdr "$(cat "/sys/class/net/$AFXDP_PORT1/address")" \
    nud permanent dev "$AFXDP_GENERATOR1"
generator1_neighbor_added=1

ip -brief address show >"$run_dir/addresses-during-test"
ethtool -S "$AFXDP_PORT0" >"$run_dir/port0-nic-before" 2>&1 || true
ethtool -S "$AFXDP_PORT1" >"$run_dir/port1-nic-before" 2>&1 || true

eal_extra=()
if [[ -n ${AFXDP_EAL_MASTER_CORE:-} ]]; then
    [[ $AFXDP_EAL_MASTER_CORE =~ ^[0-9]+$ ]] || {
        echo "AFXDP_EAL_MASTER_CORE must be numeric" >&2
        exit 64
    }
    eal_extra+=("--master-lcore" "$AFXDP_EAL_MASTER_CORE")
fi

"$manager" -l "$AFXDP_CORE_LIST" -n 4 \
    "${eal_extra[@]}" \
    "--huge-dir=$AFXDP_HUGE_DIR" \
    "--file-prefix=$AFXDP_FILE_PREFIX" \
    -- \
    -d "$AFXDP_PORT0" -D "$AFXDP_PORT1" -Q "$AFXDP_QUEUE" \
    -N -z -f "$bpf_obj" -C "$AFXDP_NATIVE_CHAIN" \
    -R "$AFXDP_READINESS_TIMEOUT" \
    -v -t 24 \
    >"$run_dir/manager.stdout" 2>"$run_dir/manager.stderr" &
manager_pid=$!
echo "combined manager launched; waiting for both chains"

sleep 5
if ! kill -0 "$manager_pid" 2>/dev/null; then
    wait "$manager_pid" || true
    manager_pid=
    echo "manager exited before traffic; see $run_dir" >&2
    exit 1
fi

ps -T -p "$manager_pid" -o pid,tid,psr,stat,comm >"$run_dir/threads-during-test"
ps --ppid "$manager_pid" -o pid,ppid,psr,stat,comm,args \
    >"$run_dir/onvm-children-during-test"
[[ $(ps --ppid "$manager_pid" -o pid= | wc -l) -eq 2 ]] || {
    echo "expected exactly two supervised ONVM child processes" >&2
    exit 1
}
ip -details link show dev "$AFXDP_PORT0" >"$run_dir/port0-link-during-test"
ip -details link show dev "$AFXDP_PORT1" >"$run_dir/port1-link-during-test"
bpftool net >"$run_dir/bpftool-during-test"
grep -Eq 'prog/xdp|xdp id' "$run_dir/port0-link-during-test" || {
    echo "Port 0 has no live XDP attachment" >&2
    exit 1
}
grep -Eq 'prog/xdp|xdp id' "$run_dir/port1-link-during-test" || {
    echo "Port 1 has no live XDP attachment" >&2
    exit 1
}
grep -Fq "$AFXDP_PORT0" "$run_dir/bpftool-during-test" || exit 1
grep -Fq "$AFXDP_PORT1" "$run_dir/bpftool-during-test" || exit 1
grep -Fq -- '--proc-type=secondary' "$run_dir/onvm-children-during-test" || exit 1
grep -Fq simple_forward "$run_dir/onvm-children-during-test" || exit 1
grep -Fq bridge "$run_dir/onvm-children-during-test" || exit 1
bpftool map show >"$run_dir/bpftool-maps-during-test"
mapfile -t xskmap_ids < <(
    awk '/xskmap.*name xsks_map/ {gsub(":", "", $1); print $1}' \
        "$run_dir/bpftool-maps-during-test"
)
(( ${#xskmap_ids[@]} >= 2 )) || {
    echo "fewer than two live xsks_map instances" >&2
    exit 1
}
: >"$run_dir/xskmap-dumps-during-test"
for map_id in "${xskmap_ids[@]}"; do
    echo "map_id=$map_id" >>"$run_dir/xskmap-dumps-during-test"
    bpftool map dump id "$map_id" >>"$run_dir/xskmap-dumps-during-test"
done
[[ $(grep -c 'key:' "$run_dir/xskmap-dumps-during-test") -ge 2 ]] || {
    echo "expected a queue entry in each manager XSKMAP" >&2
    exit 1
}

# Record the last complete pre-traffic snapshot. Final checks use deltas so
# ambient link traffic cannot satisfy the controlled-traffic assertion merely
# by having incremented a counter before this test phase.
for _ in {1..100}; do
    complete=1
    baseline_port0_rx=$(json_value port0 rx_packets || true)
    baseline_port0_tx=$(json_value port0 tx_packets || true)
    baseline_port1_rx=$(json_value port1 rx_packets || true)
    baseline_port1_tx=$(json_value port1 tx_packets || true)
    baseline_port1_copy_rx=$(json_value port1 copy_rx_packets || true)
    baseline_port1_copy_tx=$(json_value port1 copy_tx_packets || true)
    baseline_port1_zc_rx=$(json_value port1 zc_rx_packets || true)
    baseline_port1_zc_tx=$(json_value port1 zc_tx_packets || true)
    for value in "$baseline_port0_rx" "$baseline_port0_tx" \
                 "$baseline_port1_rx" "$baseline_port1_tx" \
                 "$baseline_port1_copy_rx" "$baseline_port1_copy_tx" \
                 "$baseline_port1_zc_rx" "$baseline_port1_zc_tx"; do
        [[ $value =~ ^[0-9]+$ ]] || complete=0
    done
    if [[ $AFXDP_CROSSCHAIN_MODE != off ]]; then
        grep -Fq '"crosschain_ready":true' "$run_dir/manager.stdout" || complete=0
    fi
    (( complete == 1 )) && break
    sleep 0.1
done
(( complete == 1 )) || {
    echo "manager did not publish a complete parseable pre-traffic snapshot" >&2
    exit 1
}
{
    echo "port0_rx=$baseline_port0_rx"
    echo "port0_tx=$baseline_port0_tx"
    echo "port1_rx=$baseline_port1_rx"
    echo "port1_tx=$baseline_port1_tx"
    echo "port1_copy_rx=$baseline_port1_copy_rx"
    echo "port1_copy_tx=$baseline_port1_copy_tx"
    echo "port1_zc_rx=$baseline_port1_zc_rx"
    echo "port1_zc_tx=$baseline_port1_zc_tx"
} >"$run_dir/pre-traffic-counters.env"
if [[ $AFXDP_CROSSCHAIN_MODE != off ]]; then
    baseline_crosschain=$(crosschain_json)
    printf '%s\n' "$baseline_crosschain" >"$run_dir/crosschain-before.json"
fi

# Basic smoke traffic. Replies are not required: the reflected request frames
# themselves must traverse the selected DUT chain and increment its counters.
set +e
echo "sending simultaneous ping smoke traffic"
ping -I "$AFXDP_GENERATOR0" -c 4 -i 0.2 -W 1 "$AFXDP_TEST_IP0" \
    >"$run_dir/ping0.stdout" 2>"$run_dir/ping0.stderr" &
ping0_pid=$!
ping -I "$AFXDP_GENERATOR1" -c 4 -i 0.2 -W 1 "$AFXDP_TEST_IP1" \
    >"$run_dir/ping1.stdout" 2>"$run_dir/ping1.stderr" &
ping1_pid=$!
wait "$ping0_pid"
printf '%s\n' "$?" >"$run_dir/ping0.exitcode"
wait "$ping1_pid"
printf '%s\n' "$?" >"$run_dir/ping1.exitcode"

# Guaranteed L2 frames on both links, still at smoke-test rate.
arping -0 -q -c 32 -W 0.02 -i "$AFXDP_GENERATOR0" "$AFXDP_TEST_IP0" \
    >"$run_dir/arping0.stdout" 2>"$run_dir/arping0.stderr" &
arping0_pid=$!
arping -0 -q -c 32 -W 0.02 -i "$AFXDP_GENERATOR1" "$AFXDP_TEST_IP1" \
    >"$run_dir/arping1.stdout" 2>"$run_dir/arping1.stderr" &
arping1_pid=$!
wait "$arping0_pid"
printf '%s\n' "$?" >"$run_dir/arping0.exitcode"
wait "$arping1_pid"
printf '%s\n' "$?" >"$run_dir/arping1.exitcode"
set -e

# Optional higher-rate kernel pktgen phase. It is bounded and cleans up only
# devices/module state created by this run.
if [[ ${AFXDP_RUN_PKTGEN:-1} -eq 1 ]]; then
    echo "sending bounded simultaneous kernel-pktgen traffic"
    if [[ ! -d /proc/net/pktgen ]]; then
        modprobe pktgen
        pktgen_loaded_here=1
    fi
    generator_cpus=$(cat "/sys/devices/system/node/node${AFXDP_GENERATOR_NUMA_NODE}/cpulist")
    first_generator_cpu=${generator_cpus%%-*}
    second_generator_cpu=$((first_generator_cpu + 1))
    thread0="/proc/net/pktgen/kpktgend_${first_generator_cpu}"
    thread1="/proc/net/pktgen/kpktgend_${second_generator_cpu}"
    [[ -w $thread0 && -w $thread1 ]] || {
        echo "pktgen threads unavailable: $thread0 $thread1" >&2
        exit 1
    }
    if [[ $pktgen_loaded_here -eq 0 ]]; then
        for thread in "$thread0" "$thread1"; do
            if grep -Eq '^(Running|Stopped):[[:space:]]*[^[:space:]]' "$thread"; then
                echo "refusing to alter a pktgen thread already owning devices: $thread" >&2
                exit 1
            fi
        done
        for iface in "$AFXDP_GENERATOR0" "$AFXDP_GENERATOR1"; do
            if [[ -e /proc/net/pktgen/$iface ]]; then
                echo "refusing to reuse existing pktgen device: $iface" >&2
                exit 1
            fi
        done
    fi
    printf '%s\n' rem_device_all >"$thread0"
    printf '%s\n' rem_device_all >"$thread1"
    printf 'add_device %s\n' "$AFXDP_GENERATOR0" >"$thread0"
    printf 'add_device %s\n' "$AFXDP_GENERATOR1" >"$thread1"
    for iface in "$AFXDP_GENERATOR0" "$AFXDP_GENERATOR1"; do
        dev_file="/proc/net/pktgen/$iface"
        [[ -w $dev_file ]] || { echo "missing pktgen device $dev_file" >&2; exit 1; }
        printf '%s\n' 'count 20000' >"$dev_file"
        printf '%s\n' 'clone_skb 0' >"$dev_file"
        printf '%s\n' 'pkt_size 128' >"$dev_file"
        printf '%s\n' 'ratep 20000' >"$dev_file"
    done
    printf 'dst_mac %s\n' "$(cat "/sys/class/net/$AFXDP_PORT0/address")" \
        >"/proc/net/pktgen/$AFXDP_GENERATOR0"
    printf 'dst_mac %s\n' "$(cat "/sys/class/net/$AFXDP_PORT1/address")" \
        >"/proc/net/pktgen/$AFXDP_GENERATOR1"
    printf '%s\n' start >"/proc/net/pktgen/pgctrl"
    cat "/proc/net/pktgen/$AFXDP_GENERATOR0" >"$run_dir/pktgen0.result"
    cat "/proc/net/pktgen/$AFXDP_GENERATOR1" >"$run_dir/pktgen1.result"
    grep -Fq 'Result: OK:' "$run_dir/pktgen0.result" || {
        echo "pktgen did not complete successfully on $AFXDP_GENERATOR0" >&2
        exit 1
    }
    grep -Fq 'Result: OK:' "$run_dir/pktgen1.result" || {
        echo "pktgen did not complete successfully on $AFXDP_GENERATOR1" >&2
        exit 1
    }
fi

set +e
wait "$manager_pid"
manager_rc=$?
set -e
manager_pid=
printf '%s\n' "$manager_rc" >"$run_dir/manager.exitcode"
[[ $manager_rc -eq 0 ]] || { echo "manager failed with $manager_rc" >&2; exit 1; }

ethtool -S "$AFXDP_PORT0" >"$run_dir/port0-nic-after" 2>&1 || true
ethtool -S "$AFXDP_PORT1" >"$run_dir/port1-nic-after" 2>&1 || true

require_positive() {
    local label=$1
    local value=$2
    [[ $value =~ ^[0-9]+$ && $value -gt 0 ]] || {
        echo "$label did not increment (value='$value')" >&2
        exit 1
    }
    printf '%s=%s\n' "$label" "$value" >>"$run_dir/counter-verification.env"
}

require_increment() {
    local label=$1
    local before=$2
    local after=$3
    local delta
    [[ $before =~ ^[0-9]+$ && $after =~ ^[0-9]+$ ]] || {
        echo "$label has a nonnumeric snapshot (before='$before', after='$after')" >&2
        exit 1
    }
    delta=$((after - before))
    (( delta > 0 )) || {
        echo "$label did not increment after controlled traffic (before=$before, after=$after)" >&2
        exit 1
    }
    printf '%s=%s\n' "$label" "$delta" >>"$run_dir/counter-verification.env"
}

require_zero() {
    local label=$1
    local value=$2
    [[ $value =~ ^[0-9]+$ && $value -eq 0 ]] || {
        echo "$label is nonzero (value='$value')" >&2
        exit 1
    }
    printf '%s=%s\n' "$label" "$value" >>"$run_dir/counter-verification.env"
}

final_port0_rx=$(json_value port0 rx_packets)
final_port0_tx=$(json_value port0 tx_packets)
final_port1_rx=$(json_value port1 rx_packets)
final_port1_tx=$(json_value port1 tx_packets)
final_port1_copy_rx=$(json_value port1 copy_rx_packets)
final_port1_copy_tx=$(json_value port1 copy_tx_packets)
final_port1_zc_rx=$(json_value port1 zc_rx_packets)
final_port1_zc_tx=$(json_value port1 zc_tx_packets)
require_increment port0_rx_delta "$baseline_port0_rx" "$final_port0_rx"
require_increment port1_rx_delta "$baseline_port1_rx" "$final_port1_rx"
# Zero copy: Port-1 packets cross into ONVM as their own UMEM frames.
require_increment port1_zc_rx_delta "$baseline_port1_zc_rx" "$final_port1_zc_rx"
case $AFXDP_CROSSCHAIN_MODE in
    off)
        require_increment port0_tx_delta "$baseline_port0_tx" "$final_port0_tx"
        require_increment port1_tx_delta "$baseline_port1_tx" "$final_port1_tx"
        require_increment port1_zc_tx_delta "$baseline_port1_zc_tx" "$final_port1_zc_tx"
        ;;
    a2o)
        require_increment port1_tx_delta "$baseline_port1_tx" "$final_port1_tx"
        require_increment port1_zc_tx_delta "$baseline_port1_zc_tx" "$final_port1_zc_tx"
        ;;
    o2a)
        require_increment port0_tx_delta "$baseline_port0_tx" "$final_port0_tx"
        ;;
    bidir)
        require_increment port0_tx_delta "$baseline_port0_tx" "$final_port0_tx"
        require_increment port1_tx_delta "$baseline_port1_tx" "$final_port1_tx"
        require_increment port1_zc_tx_delta "$baseline_port1_zc_tx" "$final_port1_zc_tx"
        ;;
esac
# ... and none of them was copied.
for pair in "port1_copy_rx:$baseline_port1_copy_rx:$final_port1_copy_rx" \
            "port1_copy_tx:$baseline_port1_copy_tx:$final_port1_copy_tx"; do
    IFS=: read -r label before after <<<"$pair"
    (( after - before == 0 )) || {
        echo "zero-copy check failed: $label advanced by $((after - before))" >&2
        exit 1
    }
    printf '%s_delta=0\n' "$label" >>"$run_dir/counter-verification.env"
done

if [[ $AFXDP_CROSSCHAIN_MODE != off ]]; then
    final_crosschain=$(crosschain_json)
    [[ -n $final_crosschain ]] || { echo "missing cross-chain JSON status" >&2; exit 1; }
    printf '%s\n' "$final_crosschain" >"$run_dir/crosschain-after.json"
    grep -F '"crosschain_ready":true' "$run_dir/manager.stdout" \
        >"$run_dir/crosschain-stats.jsonl"
    grep -Fq "\"mode\":\"$AFXDP_CROSSCHAIN_MODE\"" \
        "$run_dir/crosschain-after.json" || {
        echo "cross-chain status mode does not match configuration" >&2
        exit 1
    }
    for key in malformed_desc wrong_owner_slice hop_guard_rejects \
               a2o_ring_full a2o_desc_exhausted a2o_mbuf_exhausted \
               a2o_import_drops o2a_ring_full o2a_desc_exhausted \
               o2a_frame_exhausted o2a_frame_reserve_blocked \
               o2a_import_drops; do
        require_zero "crosschain_${key}" \
            "$(crosschain_value "$final_crosschain" "$key")"
    done
    case $AFXDP_CROSSCHAIN_MODE in
        a2o|bidir)
            require_increment crosschain_a2o_enqueued \
                "$(crosschain_value "$baseline_crosschain" a2o_enqueued)" \
                "$(crosschain_value "$final_crosschain" a2o_enqueued)"
            require_increment crosschain_a2o_dequeued \
                "$(crosschain_value "$baseline_crosschain" a2o_dequeued)" \
                "$(crosschain_value "$final_crosschain" a2o_dequeued)"
            ;;
    esac
    case $AFXDP_CROSSCHAIN_MODE in
        o2a|bidir)
            require_increment crosschain_o2a_enqueued \
                "$(crosschain_value "$baseline_crosschain" o2a_enqueued)" \
                "$(crosschain_value "$final_crosschain" o2a_enqueued)"
            require_increment crosschain_o2a_dequeued \
                "$(crosschain_value "$baseline_crosschain" o2a_dequeued)" \
                "$(crosschain_value "$final_crosschain" o2a_dequeued)"
            ;;
    esac
fi

# A same-port frame whose destination MAC is left unchanged can be hairpinned
# by the mlx5 embedded switch and re-enter the XSK indefinitely. Every manager
# RX packet in this bounded run must be covered by a physical NIC RX packet;
# the physical snapshots deliberately span a wider interval than the manager
# pre/final snapshots.
port0_phy_rx_before=$(nic_stat_value "$run_dir/port0-nic-before" rx_packets_phy)
port0_phy_rx_after=$(nic_stat_value "$run_dir/port0-nic-after" rx_packets_phy)
port1_phy_rx_before=$(nic_stat_value "$run_dir/port1-nic-before" rx_packets_phy)
port1_phy_rx_after=$(nic_stat_value "$run_dir/port1-nic-after" rx_packets_phy)
require_increment port0_physical_rx_delta "$port0_phy_rx_before" "$port0_phy_rx_after"
require_increment port1_physical_rx_delta "$port1_phy_rx_before" "$port1_phy_rx_after"
port0_rx_delta=$((final_port0_rx - baseline_port0_rx))
port1_rx_delta=$((final_port1_rx - baseline_port1_rx))
port0_physical_rx_delta=$((port0_phy_rx_after - port0_phy_rx_before))
port1_physical_rx_delta=$((port1_phy_rx_after - port1_phy_rx_before))
(( port0_rx_delta <= port0_physical_rx_delta )) || {
    echo "Port 0 manager RX exceeds physical RX; possible e-switch recirculation (manager=$port0_rx_delta physical=$port0_physical_rx_delta)" >&2
    exit 1
}
(( port1_rx_delta <= port1_physical_rx_delta )) || {
    echo "Port 1 manager RX exceeds physical RX; possible e-switch recirculation (manager=$port1_rx_delta physical=$port1_physical_rx_delta)" >&2
    exit 1
}
for port in port0 port1; do
    for key in rx_dropped tx_dropped fill_exhausted allocator_exhausted \
        holder_exhausted mbuf_exhausted invalid_frame_returns \
        duplicate_frame_returns wrong_slice_returns illegal_frame_transitions \
        copy_rx_failures copy_tx_failures unsupported_mbuf kernel_rx_dropped \
        kernel_rx_invalid_descs kernel_tx_invalid_descs kernel_rx_ring_full; do
        require_zero "${port}_${key}" "$(json_value "$port" "$key")"
    done
done

native_nf_rx=$(grep -E 'NF 0: RX [1-9][0-9]* pkts' "$run_dir/manager.stdout" | tail -n 1 | sed -E 's/.*RX ([0-9]+) pkts.*/\1/')
onvm_nf1_rx=$(grep -E 'service 1 .*RX=[1-9][0-9]*' "$run_dir/manager.stdout" | tail -n 1 | sed -E 's/.*RX=([0-9]+).*/\1/')
onvm_nf2_rx=$(grep -E 'service 2 .*RX=[1-9][0-9]*' "$run_dir/manager.stdout" | tail -n 1 | sed -E 's/.*RX=([0-9]+).*/\1/' || true)
require_positive native_nf_rx "$native_nf_rx"
require_positive onvm_nf1_rx "$onvm_nf1_rx"
if [[ $AFXDP_CROSSCHAIN_MODE != o2a ]]; then
    require_positive onvm_nf2_rx "$onvm_nf2_rx"
fi
numa_cpus=$(cat "/sys/devices/system/node/node${AFXDP_NUMA_NODE}/cpulist")
base_core=${numa_cpus%%-*}
manager_core=${AFXDP_MANAGER_CORE:-$((base_core + 3))}
required_worker_cores=(
    "$base_core" "$manager_core" "$((base_core + 4))" "$((base_core + 5))"
)
if (( native_chain_length > 1 )); then
    required_worker_cores+=("$((base_core + 1))")
    if [[ -n ${AFXDP_NATIVE_NF_CORES:-} ]]; then
        IFS=',' read -r -a native_cores <<<"$AFXDP_NATIVE_NF_CORES"
    else
        native_cores=()
        for ((i=0; i<native_chain_length; i++)); do
            native_cores+=("$((base_core + 2 + i))")
        done
    fi
    required_worker_cores+=("${native_cores[@]:0:native_chain_length}")
fi
for core in "${required_worker_cores[@]}"; do
    grep -Fq "Thread pinned to core $core" "$run_dir/manager.stdout" || {
        echo "missing worker affinity evidence for core $core" >&2
        exit 1
    }
done
if [[ -n ${AFXDP_ONVM_NF_CORES:-} ]]; then
    IFS=',' read -r -a onvm_cores <<<"$AFXDP_ONVM_NF_CORES"
else
    onvm_cores=("$((base_core + 6))" "$((base_core + 7))")
fi
grep -Eq "service 1 core ${onvm_cores[0]}" "$run_dir/manager.stdout" || exit 1
grep -Eq "service 2 core ${onvm_cores[1]}" "$run_dir/manager.stdout" || exit 1

if ip -details link show dev "$AFXDP_PORT0" | grep -Eq 'prog/xdp|xdp id' ||
   ip -details link show dev "$AFXDP_PORT1" | grep -Eq 'prog/xdp|xdp id'; then
    echo "traffic gate leaked an XDP attachment" >&2
    exit 1
fi

{
    echo "result=PASS"
    echo "traffic_sources=simultaneous_independent_links"
    echo "runtime_cross_chain_handoff=$AFXDP_CROSSCHAIN_MODE"
    echo "a2o_after_native=$AFXDP_A2O_AFTER_NATIVE"
    echo "a2o_target_service=$AFXDP_A2O_TARGET_SERVICE"
    echo "o2a_after_service=$AFXDP_O2A_AFTER_SERVICE"
    echo "o2a_target_native=$AFXDP_O2A_TARGET_NATIVE"
    echo "performance_claims=not_evaluated"
} >"$run_dir/traffic-claim-report.env"

echo "traffic counter summary:"
grep -E '^(port0_(rx|tx|physical_rx)(_delta)?|port1_(rx|tx|zc_rx|zc_tx|copy_rx|copy_tx|physical_rx)(_delta)?|native_nf_rx|onvm_nf[12]_rx)=' \
    "$run_dir/counter-verification.env"
echo "error/drop counter checks: PASS"
echo "combined simultaneous traffic gate passed: $run_dir"
