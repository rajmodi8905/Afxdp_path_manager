#!/usr/bin/env bash
set -euo pipefail

if [[ ${EUID} -ne 0 ]]; then
    echo "This test needs root for XDP, hugepages, NIC channels, and pktgen." >&2
    exit 77
fi
if [[ ${AFXDP_CAPACITY_CONFIRM:-} != YES ]]; then
    echo "Refusing to generate saturation traffic without AFXDP_CAPACITY_CONFIRM=YES." >&2
    exit 64
fi

repo_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=../config/paper-combined.env
source "$repo_dir/config/paper-combined.env"
case $AFXDP_CROSSCHAIN_MODE in
    off|a2o|o2a|bidir) ;;
    *) echo "AFXDP_CROSSCHAIN_MODE must be off, a2o, o2a, or bidir" >&2; exit 64 ;;
esac
run_id=${RUN_ID:-$(date -u +%Y%m%dT%H%M%SZ)}
run_dir="$repo_dir/logs/stage-9/$run_id-capacity"
manager="$repo_dir/onvm/onvm_mgr/build/onvm_mgr_combined"
bpf_obj="$repo_dir/onvm/onvm_mgr/afxdp/af_xdp_kern.o"
duration=${AFXDP_CAP_DURATION:-10}
settle=${AFXDP_CAP_SETTLE:-4}
threads_per_port=${AFXDP_CAP_THREADS_PER_PORT:-4}
# pktgen size excludes the four-byte FCS: 60/124/508/1020 are
# 64/128/512/1024-byte wire frames.
packet_sizes=${AFXDP_CAP_PACKET_SIZES:-"60 124 508 1020"}
burst=${AFXDP_CAP_BURST:-32}
onvm_chain_length=${AFXDP_ONVM_CHAIN_LENGTH:-2}
restart_service=${AFXDP_CAP_RESTART_SERVICE:-}

[[ $onvm_chain_length =~ ^[0-9]+$ && $onvm_chain_length -ge 2 && $onvm_chain_length -le 4 ]] || {
    echo "AFXDP_ONVM_CHAIN_LENGTH must be 2..4" >&2; exit 64;
}
if [[ -n $restart_service ]] &&
   ! [[ $restart_service =~ ^[0-9]+$ && $restart_service -ge 1 &&
        $restart_service -le $onvm_chain_length ]]; then
    echo "AFXDP_CAP_RESTART_SERVICE must name a configured ONVM service" >&2
    exit 64
fi
native_chain_length=$((1 + $(tr -cd ',' <<<"$AFXDP_NATIVE_CHAIN" | wc -c)))
[[ $native_chain_length -ge 1 && $native_chain_length -le 4 ]] || {
    echo "capacity harness supports 1..4 native NFs" >&2; exit 64;
}

[[ $duration =~ ^[0-9]+$ && $duration -ge 1 && $duration -le 120 ]] || {
    echo "AFXDP_CAP_DURATION must be 1..120 seconds" >&2; exit 64;
}
[[ $settle =~ ^[0-9]+$ && $settle -ge 2 && $settle -le 30 ]] || {
    echo "AFXDP_CAP_SETTLE must be 2..30 seconds" >&2; exit 64;
}
[[ $threads_per_port =~ ^[0-9]+$ && $threads_per_port -ge 1 && $threads_per_port -le 4 ]] || {
    echo "AFXDP_CAP_THREADS_PER_PORT must be 1..4" >&2; exit 64;
}
for size in $packet_sizes; do
    [[ $size =~ ^[0-9]+$ && $size -ge 60 && $size -le 1020 ]] || {
        echo "each pktgen size must be 60..1020 bytes" >&2; exit 64;
    }
done

[[ -x $manager && -r $bpf_obj ]] || {
    echo "missing manager or BPF object; run scripts/build_combined_release.sh" >&2
    exit 1
}
validation_mode=0
if grep -Fqx 'AFXDP_BUILD_MODE=validation' < <(strings "$manager"); then
    validation_mode=1
fi
if (( validation_mode == 1 )) && [[ ${AFXDP_CAP_ALLOW_VALIDATION:-} != YES ]]; then
    echo "capacity testing requires the release manager, not VALIDATION=1" >&2
    echo "run as the normal user: scripts/build_combined_release.sh" >&2
    exit 1
fi

mkdir -p "$run_dir"
exec > >(tee -a "$run_dir/capacity-test.log") 2>&1
echo "capacity evidence: $run_dir"
{
    echo "mode=$AFXDP_CROSSCHAIN_MODE"
    echo "a2o_after_native=$AFXDP_A2O_AFTER_NATIVE"
    echo "a2o_target_service=$AFXDP_A2O_TARGET_SERVICE"
    echo "o2a_after_service=$AFXDP_O2A_AFTER_SERVICE"
    echo "o2a_target_native=$AFXDP_O2A_TARGET_NATIVE"
} >"$run_dir/crosschain-config.env"

huge_dir=$(mktemp -d /tmp/afxdp-combined-capacity-huge.XXXXXX)
hp_file="/sys/devices/system/node/node${AFXDP_NUMA_NODE}/hugepages/hugepages-2048kB/nr_hugepages"
original_hugepages=$(cat "$hp_file")
requested_hugepages=$AFXDP_HUGEPAGES_2M
(( original_hugepages > requested_hugepages )) && requested_hugepages=$original_hugepages
mounted=0
manager_pid=
pktgen_start_pid=
pktgen_running=0
pktgen_loaded_here=0
restart_completed=0
restart_old_pid=
restart_new_pid=
port0_channels_changed=0
port1_channels_changed=0
port0_original_channels=
port1_original_channels=
declare -a selected_threads=()
declare -a selected_devices=()

cleanup() {
    set +e
    if [[ $pktgen_running -eq 1 && -w /proc/net/pktgen/pgctrl ]]; then
        printf '%s\n' stop >/proc/net/pktgen/pgctrl
    fi
    [[ -n ${pktgen_start_pid:-} ]] && wait "$pktgen_start_pid" 2>/dev/null
    for thread in "${selected_threads[@]}"; do
        [[ -w /proc/net/pktgen/kpktgend_$thread ]] && \
            printf '%s\n' rem_device_all >"/proc/net/pktgen/kpktgend_$thread"
    done
    if [[ -n ${manager_pid:-} ]] && kill -0 "$manager_pid" 2>/dev/null; then
        kill -INT "$manager_pid" 2>/dev/null
        wait "$manager_pid" 2>/dev/null
    fi
    [[ $pktgen_loaded_here -eq 1 ]] && modprobe -r pktgen 2>/dev/null
    [[ $port0_channels_changed -eq 1 ]] && \
        ethtool -L "$AFXDP_PORT0" combined "$port0_original_channels" 2>/dev/null
    [[ $port1_channels_changed -eq 1 ]] && \
        ethtool -L "$AFXDP_PORT1" combined "$port1_original_channels" 2>/dev/null
    [[ $mounted -eq 1 ]] && umount "$huge_dir" 2>/dev/null
    rmdir "$huge_dir" 2>/dev/null
    printf '%s\n' "$original_hugepages" >"$hp_file" 2>/dev/null
    if [[ -n ${SUDO_UID:-} && -d $run_dir ]]; then
        chown -R "$SUDO_UID:${SUDO_GID:-$SUDO_UID}" "$run_dir" 2>/dev/null
    fi
}
trap cleanup EXIT INT TERM

current_channels() {
    ethtool -l "$1" | awk '/Current hardware settings:/{on=1;next} on && $1=="Combined:"{print $2;exit}'
}
check_iface() {
    local iface=$1 node=$2
    [[ -d /sys/class/net/$iface ]] || { echo "missing $iface" >&2; exit 1; }
    [[ $(cat "/sys/class/net/$iface/operstate") == up ]] || { echo "$iface is down" >&2; exit 1; }
    [[ $(cat "/sys/class/net/$iface/device/numa_node") == "$node" ]] || {
        echo "$iface is not on NUMA node $node" >&2; exit 1;
    }
}
check_iface "$AFXDP_PORT0" "$AFXDP_NUMA_NODE"
check_iface "$AFXDP_PORT1" "$AFXDP_NUMA_NODE"
check_iface "$AFXDP_GENERATOR0" "$AFXDP_GENERATOR_NUMA_NODE"
check_iface "$AFXDP_GENERATOR1" "$AFXDP_GENERATOR_NUMA_NODE"
for iface in "$AFXDP_PORT0" "$AFXDP_PORT1"; do
    ip -details link show dev "$iface" | grep -Eq 'prog/xdp|xdp id' && {
        echo "refusing to replace an existing XDP attachment on $iface" >&2; exit 1;
    }
done

port0_original_channels=$(current_channels "$AFXDP_PORT0")
port1_original_channels=$(current_channels "$AFXDP_PORT1")
generator0_channels=$(current_channels "$AFXDP_GENERATOR0")
generator1_channels=$(current_channels "$AFXDP_GENERATOR1")
for value in "$port0_original_channels" "$port1_original_channels" \
             "$generator0_channels" "$generator1_channels"; do
    [[ $value =~ ^[0-9]+$ ]] || { echo "could not read NIC channel counts" >&2; exit 1; }
done
(( generator0_channels >= threads_per_port && generator1_channels >= threads_per_port )) || {
    echo "generator NICs do not have enough active TX queues" >&2; exit 1;
}
if (( port0_original_channels != AFXDP_TEST_RX_CHANNELS )); then
    ethtool -L "$AFXDP_PORT0" combined "$AFXDP_TEST_RX_CHANNELS"
    port0_channels_changed=1
fi
if (( port1_original_channels != AFXDP_TEST_RX_CHANNELS )); then
    ethtool -L "$AFXDP_PORT1" combined "$AFXDP_TEST_RX_CHANNELS"
    port1_channels_changed=1
fi

mapfile -t generator_cpus < <(lscpu -p=CPU,NODE | awk -F, -v n="$AFXDP_GENERATOR_NUMA_NODE" '$1!~/^#/ && $2==n {print $1}')
needed_cpus=$((threads_per_port * 2))
(( ${#generator_cpus[@]} >= needed_cpus )) || { echo "not enough generator NUMA CPUs" >&2; exit 1; }
for ((i=0; i<needed_cpus; i++)); do selected_threads+=("${generator_cpus[$i]}"); done

if [[ ! -d /proc/net/pktgen ]]; then
    modprobe pktgen
    pktgen_loaded_here=1
fi
for thread_file in /proc/net/pktgen/kpktgend_*; do
    if grep -Eq '^(Running|Stopped):[[:space:]]*[^[:space:]]' "$thread_file"; then
        echo "refusing to share active pktgen state: $thread_file" >&2
        exit 1
    fi
done

printf '%s\n' "$requested_hugepages" >"$hp_file"
(( $(cat "$hp_file") >= AFXDP_HUGEPAGES_2M )) || { echo "insufficient NUMA-3 hugepages" >&2; exit 1; }
mount -t hugetlbfs -o pagesize=2M none "$huge_dir"
mounted=1
export AFXDP_HUGE_DIR="$huge_dir"
export AFXDP_FILE_PREFIX="afxdp_capacity_${run_id//[^[:alnum:]]/_}"
export AFXDP_CHILD_LOG_DIR="$run_dir"

case_count=$(wc -w <<<"$packet_sizes")
manager_ttl=$((20 + case_count * (duration + settle + 3)))
eal_extra=()
if [[ -n ${AFXDP_EAL_MASTER_CORE:-} ]]; then
    [[ $AFXDP_EAL_MASTER_CORE =~ ^[0-9]+$ ]] || {
        echo "AFXDP_EAL_MASTER_CORE must be numeric" >&2; exit 64;
    }
    eal_extra+=("--master-lcore" "$AFXDP_EAL_MASTER_CORE")
fi
stdbuf -oL -eL "$manager" -l "$AFXDP_CORE_LIST" -n 4 \
    "${eal_extra[@]}" "--huge-dir=$AFXDP_HUGE_DIR" \
    "--file-prefix=$AFXDP_FILE_PREFIX" -- \
    -d "$AFXDP_PORT0" -D "$AFXDP_PORT1" -Q "$AFXDP_QUEUE" \
    -N -z -f "$bpf_obj" -C "$AFXDP_NATIVE_CHAIN" \
    -L "$onvm_chain_length" -R "$AFXDP_READINESS_TIMEOUT" -v -t "$manager_ttl" \
    >"$run_dir/manager.stdout" 2>"$run_dir/manager.stderr" &
manager_pid=$!
if (( validation_mode == 1 )); then
    echo "validation manager launched for diagnostics (pid=$manager_pid, TTL=${manager_ttl}s)"
else
    echo "release manager launched (pid=$manager_pid, TTL=${manager_ttl}s)"
fi
sleep 6
kill -0 "$manager_pid" 2>/dev/null || { echo "manager exited during startup" >&2; exit 1; }
if (( validation_mode == 1 )); then
    grep -Fq 'build_mode=validation' "$run_dir/manager.stdout" || { echo "manager did not report validation mode" >&2; exit 1; }
else
    grep -Fq 'build_mode=release' "$run_dir/manager.stdout" || { echo "manager did not report release mode" >&2; exit 1; }
fi
grep -Fq "AF_XDP $AFXDP_PORT0 zero-copy active: yes" "$run_dir/manager.stdout" || exit 1
grep -Fq "AF_XDP $AFXDP_PORT1 zero-copy active: yes" "$run_dir/manager.stdout" || exit 1
for _ in {1..100}; do
    complete=1
    grep -Fq '"port":"port0"' "$run_dir/manager.stdout" || complete=0
    grep -Fq '"port":"port1"' "$run_dir/manager.stdout" || complete=0
    for ((nf=0; nf<native_chain_length; nf++)); do
        grep -Fq "\"native_nf\":$nf" "$run_dir/manager.stdout" || complete=0
    done
    for ((nf=1; nf<=onvm_chain_length; nf++)); do
        grep -Fq "\"onvm_nf\":$nf" "$run_dir/manager.stdout" || complete=0
    done
    if [[ $AFXDP_CROSSCHAIN_MODE != off ]]; then
        grep -Fq '"crosschain_ready":true' "$run_dir/manager.stdout" || complete=0
    fi
    if (( complete == 1 )); then
        break
    fi
    sleep 0.1
done
(( complete == 1 )) || {
    echo "manager did not publish a complete baseline snapshot" >&2; exit 1;
}
ps -T -p "$manager_pid" -o pid,tid,psr,stat,comm >"$run_dir/threads-startup"
ps --ppid "$manager_pid" -o pid,ppid,psr,stat,comm,args >"$run_dir/onvm-children-startup"

latest_json() {
    local marker=$1
    # Only complete lines: the manager's buffered stdout can be mid-write.
    grep -F "$marker" "$run_dir/manager.stdout" | grep '}$' | tail -n 1
}
json_key() {
    local line=$1 key=$2
    sed -nE "s/.*\"$key\":([0-9]+).*/\\1/p" <<<"$line"
}
nic_key() {
    local file=$1 key=$2
    awk -F: -v wanted="$key" '{n=$1;gsub(/[[:space:]]/,"",n);if(n==wanted){v=$2;gsub(/[[:space:]]/,"",v);print v;exit}}' "$file"
}
counter_delta() {
    local before=$1 after=$2
    [[ $before =~ ^[0-9]+$ && $after =~ ^[0-9]+$ ]] || { echo 0; return; }
    echo $((after - before))
}
pg_write() {
    local file=$1 command=$2
    printf '%s\n' "$command" >"$file"
}
snapshot_cpu() {
    awk -v cores="$AFXDP_CORE_LIST" '/^cpu[0-9]+ /{print}' /proc/stat >"$1"
}
cpu_report() {
    awk 'NR==FNR{t=0;for(i=2;i<=NF;i++)t+=$i;old[$1]=t;idle[$1]=$5+$6;next}
         {t=0;for(i=2;i<=NF;i++)t+=$i;dt=t-old[$1];di=$5+$6-idle[$1];if(dt>0)printf "%s %.2f%%\n",$1,100*(dt-di)/dt}' \
        "$1" "$2" >"$3"
}
find_service_child() {
    local parent=$1 service=$2 child cmdline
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
restart_onvm_service_under_load() {
    restart_old_pid=$(find_service_child "$manager_pid" "$restart_service" || true)
    [[ -n $restart_old_pid ]] || {
        echo "cannot find service-$restart_service child for restart" >&2
        exit 1
    }
    restart_signal=${AFXDP_CAP_RESTART_SIGNAL:-TERM}
    [[ $restart_signal == TERM || $restart_signal == KILL ]] || {
        echo "AFXDP_CAP_RESTART_SIGNAL must be TERM or KILL" >&2; exit 64; }
    echo "restarting ONVM service $restart_service under active load (pid=$restart_old_pid, SIG$restart_signal)"
    kill -"$restart_signal" "$restart_old_pid"
    restart_new_pid=
    for _ in {1..200}; do
        restart_new_pid=$(find_service_child "$manager_pid" "$restart_service" || true)
        if [[ -n $restart_new_pid && $restart_new_pid != "$restart_old_pid" ]]; then
            break
        fi
        kill -0 "$manager_pid" 2>/dev/null || break
        sleep 0.05
    done
    [[ -n $restart_new_pid && $restart_new_pid != "$restart_old_pid" ]] || {
        echo "service-$restart_service child was not restarted under load" >&2
        exit 1
    }
    restart_completed=1
    printf 'old_pid=%s\nnew_pid=%s\n' "$restart_old_pid" "$restart_new_pid" \
        >"$run_dir/restart-service-${restart_service}.env"
}

parse_pktgen_sum() {
    local port=$1 phase=$2
    local total_packets=0 total_pps=0 total_bps=0 total_errors=0 max_usec=0
    local start end
    if [[ $port -eq 0 ]]; then start=0; end=$threads_per_port; else start=$threads_per_port; end=$needed_cpus; fi
    for ((i=start; i<end; i++)); do
        local file="$phase/pktgen-${selected_threads[$i]}.result"
        local usec packets pps bps errors
        usec=$(sed -nE 's/.*Result: OK: ([0-9]+)\(.*/\1/p' "$file" | tail -n1)
        packets=$(sed -nE 's/.*usec, ([0-9]+) \(.*/\1/p' "$file" | tail -n1)
        pps=$(sed -nE 's/^[[:space:]]*([0-9]+)pps.*/\1/p' "$file" | tail -n1)
        bps=$(sed -nE 's/.*\(([0-9]+)bps\).*/\1/p' "$file" | tail -n1)
        errors=$(sed -nE 's/.*errors: ([0-9]+).*/\1/p' "$file" | tail -n1)
        for value in "$usec" "$packets" "$pps" "$bps" "$errors"; do
            [[ $value =~ ^[0-9]+$ ]] || { echo "cannot parse $file" >&2; exit 1; }
        done
        (( usec > max_usec )) && max_usec=$usec
        total_packets=$((total_packets + packets)); total_pps=$((total_pps + pps))
        total_bps=$((total_bps + bps)); total_errors=$((total_errors + errors))
    done
    echo "$total_packets $total_pps $total_bps $total_errors $max_usec"
}

csv="$run_dir/capacity-results.csv"
echo 'pktgen_size,wire_size,duration_s,p0_gen_packets,p0_gen_pps,p0_gen_bps,p0_gen_errors,p0_phy_rx,p0_mgr_rx,p0_mgr_tx,p0_tx_pps,p0_tx_bps,p0_rx_drop,p0_tx_drop,p0_kernel_drop,p0_kernel_ring_full,p0_nic_xsk_alloc_err,p0_nic_out_of_buffer,p0_nf_rx,p0_nf_tx,p0_nf_drop,p1_gen_packets,p1_gen_pps,p1_gen_bps,p1_gen_errors,p1_phy_rx,p1_mgr_rx,p1_mgr_tx,p1_tx_pps,p1_tx_bps,p1_rx_drop,p1_tx_drop,p1_kernel_drop,p1_kernel_ring_full,p1_nic_xsk_alloc_err,p1_nic_out_of_buffer,p1_copy_rx_fail,p1_copy_tx_fail,p1_nf1_rx,p1_nf1_drop,p1_nf2_rx,p1_nf2_drop,native_nf_count,p0_nf_min_rx,p0_nf_max_rx,p0_nf_total_drop,onvm_nf_count,p1_nf_min_rx,p1_nf_max_rx,p1_nf_total_drop,p0_nf_rx_ring_full,p0_nf_tx_ring_full,p0_nf_rx_ring_high_water,p0_nf_tx_ring_high_water,a2o_enqueued,a2o_dequeued,a2o_ring_full,a2o_import_drops,o2a_enqueued,o2a_dequeued,o2a_ring_full,o2a_import_drops,malformed_desc,wrong_owner_slice,hop_guard_rejects' >"$csv"

for size in $packet_sizes; do
    wire_size=$((size + 4))
    phase="$run_dir/frame-${wire_size}"
    mkdir -p "$phase"
    echo "starting saturation phase: wire_size=${wire_size}B duration=${duration}s"

    selected_devices=()
    for ((i=0; i<needed_cpus; i++)); do
        cpu=${selected_threads[$i]}
        if (( i < threads_per_port )); then
            iface=$AFXDP_GENERATOR0; queue=$i; dst_mac=$(cat "/sys/class/net/$AFXDP_PORT0/address"); dst_ip=$AFXDP_TEST_IP0
        else
            iface=$AFXDP_GENERATOR1; queue=$((i-threads_per_port)); dst_mac=$(cat "/sys/class/net/$AFXDP_PORT1/address"); dst_ip=$AFXDP_TEST_IP1
        fi
        dev="${iface}@${cpu}"
        selected_devices+=("$dev")
        thread_file="/proc/net/pktgen/kpktgend_${cpu}"
        pg_write "$thread_file" rem_device_all
        pg_write "$thread_file" "add_device $dev"
        dev_file="/proc/net/pktgen/$dev"
        [[ -w $dev_file ]] || { echo "missing $dev_file" >&2; exit 1; }
        pg_write "$dev_file" 'count 0'
        pg_write "$dev_file" 'clone_skb 0'
        pg_write "$dev_file" "pkt_size $size"
        pg_write "$dev_file" 'delay 0'
        pg_write "$dev_file" "burst $burst"
        pg_write "$dev_file" 'flag NO_TIMESTAMP'
        pg_write "$dev_file" "queue_map_min $queue"
        pg_write "$dev_file" "queue_map_max $queue"
        pg_write "$dev_file" "dst_mac $dst_mac"
        pg_write "$dev_file" "dst_min $dst_ip"
        pg_write "$dev_file" "dst_max $dst_ip"
        cat "$dev_file" >"$phase/pktgen-${cpu}.configured"
    done

    before_p0=$(latest_json '"port":"port0"')
    before_p1=$(latest_json '"port":"port1"')
    declare -a before_native=() before_onvm=()
    for ((nf=0; nf<native_chain_length; nf++)); do before_native+=("$(latest_json "\"native_nf\":$nf")"); done
    for ((nf=1; nf<=onvm_chain_length; nf++)); do before_onvm+=("$(latest_json "\"onvm_nf\":$nf")"); done
    before_n0=${before_native[0]}
    before_n1=${before_onvm[0]}
    before_n2=${before_onvm[1]}
    before_crosschain='{}'
    if [[ $AFXDP_CROSSCHAIN_MODE != off ]]; then
        before_crosschain=$(latest_json '"crosschain_ready":true')
    fi
    {
        printf '%s\n%s\n' "$before_p0" "$before_p1"
        printf '%s\n' "${before_native[@]}"
        printf '%s\n' "${before_onvm[@]}"
        printf '%s\n' "$before_crosschain"
    } >"$phase/manager-before.jsonl"
    ethtool -S "$AFXDP_PORT0" >"$phase/port0-nic-before"
    ethtool -S "$AFXDP_PORT1" >"$phase/port1-nic-before"
    snapshot_cpu "$phase/cpu-before"

    printf '%s\n' start >/proc/net/pktgen/pgctrl &
    pktgen_start_pid=$!
    pktgen_running=1
    if [[ -n $restart_service && $restart_completed -eq 0 ]]; then
        sleep 1
        restart_onvm_service_under_load
    fi
    for ((second=0; second<duration; second++)); do
        sleep 1
        kill -0 "$manager_pid" 2>/dev/null || { echo "manager exited under load" >&2; exit 1; }
    done
    printf '%s\n' stop >/proc/net/pktgen/pgctrl
    wait "$pktgen_start_pid"
    pktgen_start_pid=
    pktgen_running=0
    for ((i=0; i<needed_cpus; i++)); do
        cat "/proc/net/pktgen/${selected_devices[$i]}" >"$phase/pktgen-${selected_threads[$i]}.result"
        grep -Fq 'Result: OK:' "$phase/pktgen-${selected_threads[$i]}.result" || {
            echo "pktgen result failed on ${selected_devices[$i]}" >&2; exit 1;
        }
    done
    sleep "$settle"
    kill -0 "$manager_pid" 2>/dev/null || { echo "manager exited after load" >&2; exit 1; }

    after_p0=$(latest_json '"port":"port0"')
    after_p1=$(latest_json '"port":"port1"')
    declare -a after_native=() after_onvm=()
    for ((nf=0; nf<native_chain_length; nf++)); do after_native+=("$(latest_json "\"native_nf\":$nf")"); done
    for ((nf=1; nf<=onvm_chain_length; nf++)); do after_onvm+=("$(latest_json "\"onvm_nf\":$nf")"); done
    after_n0=${after_native[0]}
    after_n1=${after_onvm[0]}
    after_n2=${after_onvm[1]}
    after_crosschain='{}'
    if [[ $AFXDP_CROSSCHAIN_MODE != off ]]; then
        after_crosschain=$(latest_json '"crosschain_ready":true')
    fi
    {
        printf '%s\n%s\n' "$after_p0" "$after_p1"
        printf '%s\n' "${after_native[@]}"
        printf '%s\n' "${after_onvm[@]}"
        printf '%s\n' "$after_crosschain"
    } >"$phase/manager-after.jsonl"
    ethtool -S "$AFXDP_PORT0" >"$phase/port0-nic-after"
    ethtool -S "$AFXDP_PORT1" >"$phase/port1-nic-after"
    snapshot_cpu "$phase/cpu-after"
    cpu_report "$phase/cpu-before" "$phase/cpu-after" "$phase/cpu-utilization.txt"

    read -r p0_gen_packets p0_gen_pps p0_gen_bps p0_gen_errors p0_usec < <(parse_pktgen_sum 0 "$phase")
    read -r p1_gen_packets p1_gen_pps p1_gen_bps p1_gen_errors p1_usec < <(parse_pktgen_sum 1 "$phase")
    p0_phy_rx=$(counter_delta "$(nic_key "$phase/port0-nic-before" rx_packets_phy)" "$(nic_key "$phase/port0-nic-after" rx_packets_phy)")
    p1_phy_rx=$(counter_delta "$(nic_key "$phase/port1-nic-before" rx_packets_phy)" "$(nic_key "$phase/port1-nic-after" rx_packets_phy)")
    p0_nic_xsk_alloc_err=$(counter_delta "$(nic_key "$phase/port0-nic-before" rx_xsk_buff_alloc_err)" "$(nic_key "$phase/port0-nic-after" rx_xsk_buff_alloc_err)")
    p1_nic_xsk_alloc_err=$(counter_delta "$(nic_key "$phase/port1-nic-before" rx_xsk_buff_alloc_err)" "$(nic_key "$phase/port1-nic-after" rx_xsk_buff_alloc_err)")
    p0_nic_out_of_buffer=$(counter_delta "$(nic_key "$phase/port0-nic-before" rx_out_of_buffer)" "$(nic_key "$phase/port0-nic-after" rx_out_of_buffer)")
    p1_nic_out_of_buffer=$(counter_delta "$(nic_key "$phase/port1-nic-before" rx_out_of_buffer)" "$(nic_key "$phase/port1-nic-after" rx_out_of_buffer)")

    p0_mgr_rx=$(counter_delta "$(json_key "$before_p0" rx_packets)" "$(json_key "$after_p0" rx_packets)")
    p0_mgr_tx=$(counter_delta "$(json_key "$before_p0" tx_packets)" "$(json_key "$after_p0" tx_packets)")
    p0_tx_bytes=$(counter_delta "$(json_key "$before_p0" tx_bytes)" "$(json_key "$after_p0" tx_bytes)")
    p0_tx_pps=$((p0_mgr_tx * 1000000 / p0_usec)); p0_tx_bps=$((p0_tx_bytes * 8 * 1000000 / p0_usec))
    p0_rx_drop=$(counter_delta "$(json_key "$before_p0" rx_dropped)" "$(json_key "$after_p0" rx_dropped)")
    p0_tx_drop=$(counter_delta "$(json_key "$before_p0" tx_dropped)" "$(json_key "$after_p0" tx_dropped)")
    p0_kernel_drop=$(counter_delta "$(json_key "$before_p0" kernel_rx_dropped)" "$(json_key "$after_p0" kernel_rx_dropped)")
    p0_kernel_ring_full=$(counter_delta "$(json_key "$before_p0" kernel_rx_ring_full)" "$(json_key "$after_p0" kernel_rx_ring_full)")
    p0_nf_rx=$(counter_delta "$(json_key "$before_n0" rx_packets)" "$(json_key "$after_n0" rx_packets)")
    p0_nf_tx=$(counter_delta "$(json_key "$before_n0" tx_packets)" "$(json_key "$after_n0" tx_packets)")
    p0_nf_drop=$(counter_delta "$(json_key "$before_n0" drops)" "$(json_key "$after_n0" drops)")

    p1_mgr_rx=$(counter_delta "$(json_key "$before_p1" rx_packets)" "$(json_key "$after_p1" rx_packets)")
    p1_mgr_tx=$(counter_delta "$(json_key "$before_p1" tx_packets)" "$(json_key "$after_p1" tx_packets)")
    p1_tx_bytes=$(counter_delta "$(json_key "$before_p1" tx_bytes)" "$(json_key "$after_p1" tx_bytes)")
    p1_tx_pps=$((p1_mgr_tx * 1000000 / p1_usec)); p1_tx_bps=$((p1_tx_bytes * 8 * 1000000 / p1_usec))
    p1_rx_drop=$(counter_delta "$(json_key "$before_p1" rx_dropped)" "$(json_key "$after_p1" rx_dropped)")
    p1_tx_drop=$(counter_delta "$(json_key "$before_p1" tx_dropped)" "$(json_key "$after_p1" tx_dropped)")
    p1_kernel_drop=$(counter_delta "$(json_key "$before_p1" kernel_rx_dropped)" "$(json_key "$after_p1" kernel_rx_dropped)")
    p1_kernel_ring_full=$(counter_delta "$(json_key "$before_p1" kernel_rx_ring_full)" "$(json_key "$after_p1" kernel_rx_ring_full)")
    p1_copy_rx_fail=$(counter_delta "$(json_key "$before_p1" copy_rx_failures)" "$(json_key "$after_p1" copy_rx_failures)")
    p1_copy_tx_fail=$(counter_delta "$(json_key "$before_p1" copy_tx_failures)" "$(json_key "$after_p1" copy_tx_failures)")
    p1_nf1_rx=$(counter_delta "$(json_key "$before_n1" rx_packets)" "$(json_key "$after_n1" rx_packets)")
    p1_nf1_drop=$(( $(counter_delta "$(json_key "$before_n1" rx_drops)" "$(json_key "$after_n1" rx_drops)") + $(counter_delta "$(json_key "$before_n1" tx_drops)" "$(json_key "$after_n1" tx_drops)") ))
    p1_nf2_rx=$(counter_delta "$(json_key "$before_n2" rx_packets)" "$(json_key "$after_n2" rx_packets)")
    p1_nf2_drop=$(( $(counter_delta "$(json_key "$before_n2" rx_drops)" "$(json_key "$after_n2" rx_drops)") + $(counter_delta "$(json_key "$before_n2" tx_drops)" "$(json_key "$after_n2" tx_drops)") ))

    a2o_enqueued=$(counter_delta "$(json_key "$before_crosschain" a2o_enqueued)" "$(json_key "$after_crosschain" a2o_enqueued)")
    a2o_dequeued=$(counter_delta "$(json_key "$before_crosschain" a2o_dequeued)" "$(json_key "$after_crosschain" a2o_dequeued)")
    a2o_ring_full=$(counter_delta "$(json_key "$before_crosschain" a2o_ring_full)" "$(json_key "$after_crosschain" a2o_ring_full)")
    a2o_import_drops=$(counter_delta "$(json_key "$before_crosschain" a2o_import_drops)" "$(json_key "$after_crosschain" a2o_import_drops)")
    o2a_enqueued=$(counter_delta "$(json_key "$before_crosschain" o2a_enqueued)" "$(json_key "$after_crosschain" o2a_enqueued)")
    o2a_dequeued=$(counter_delta "$(json_key "$before_crosschain" o2a_dequeued)" "$(json_key "$after_crosschain" o2a_dequeued)")
    o2a_ring_full=$(counter_delta "$(json_key "$before_crosschain" o2a_ring_full)" "$(json_key "$after_crosschain" o2a_ring_full)")
    o2a_import_drops=$(counter_delta "$(json_key "$before_crosschain" o2a_import_drops)" "$(json_key "$after_crosschain" o2a_import_drops)")
    malformed_desc=$(counter_delta "$(json_key "$before_crosschain" malformed_desc)" "$(json_key "$after_crosschain" malformed_desc)")
    wrong_owner_slice=$(counter_delta "$(json_key "$before_crosschain" wrong_owner_slice)" "$(json_key "$after_crosschain" wrong_owner_slice)")
    hop_guard_rejects=$(counter_delta "$(json_key "$before_crosschain" hop_guard_rejects)" "$(json_key "$after_crosschain" hop_guard_rejects)")

    p0_nf_min_rx=-1; p0_nf_max_rx=0; p0_nf_total_drop=0
    p0_nf_rx_ring_full=0; p0_nf_tx_ring_full=0
    p0_nf_rx_ring_high_water=0; p0_nf_tx_ring_high_water=0
    for ((nf=0; nf<native_chain_length; nf++)); do
        nf_rx=$(counter_delta "$(json_key "${before_native[$nf]}" rx_packets)" "$(json_key "${after_native[$nf]}" rx_packets)")
        nf_drop=$(counter_delta "$(json_key "${before_native[$nf]}" drops)" "$(json_key "${after_native[$nf]}" drops)")
        (( p0_nf_min_rx < 0 || nf_rx < p0_nf_min_rx )) && p0_nf_min_rx=$nf_rx
        (( nf_rx > p0_nf_max_rx )) && p0_nf_max_rx=$nf_rx
        p0_nf_total_drop=$((p0_nf_total_drop + nf_drop))
        p0_nf_rx_ring_full=$((p0_nf_rx_ring_full + $(counter_delta "$(json_key "${before_native[$nf]}" rx_ring_full)" "$(json_key "${after_native[$nf]}" rx_ring_full)")))
        p0_nf_tx_ring_full=$((p0_nf_tx_ring_full + $(counter_delta "$(json_key "${before_native[$nf]}" tx_ring_full)" "$(json_key "${after_native[$nf]}" tx_ring_full)")))
        nf_rx_hwm=$(json_key "${after_native[$nf]}" rx_ring_high_water)
        nf_tx_hwm=$(json_key "${after_native[$nf]}" tx_ring_high_water)
        (( nf_rx_hwm > p0_nf_rx_ring_high_water )) && p0_nf_rx_ring_high_water=$nf_rx_hwm
        (( nf_tx_hwm > p0_nf_tx_ring_high_water )) && p0_nf_tx_ring_high_water=$nf_tx_hwm
    done
    p1_nf_min_rx=-1; p1_nf_max_rx=0; p1_nf_total_drop=0
    for ((nf=0; nf<onvm_chain_length; nf++)); do
        nf_rx=$(counter_delta "$(json_key "${before_onvm[$nf]}" rx_packets)" "$(json_key "${after_onvm[$nf]}" rx_packets)")
        nf_drop=$(( $(counter_delta "$(json_key "${before_onvm[$nf]}" rx_drops)" "$(json_key "${after_onvm[$nf]}" rx_drops)") + $(counter_delta "$(json_key "${before_onvm[$nf]}" tx_drops)" "$(json_key "${after_onvm[$nf]}" tx_drops)") ))
        (( p1_nf_min_rx < 0 || nf_rx < p1_nf_min_rx )) && p1_nf_min_rx=$nf_rx
        (( nf_rx > p1_nf_max_rx )) && p1_nf_max_rx=$nf_rx
        p1_nf_total_drop=$((p1_nf_total_drop + nf_drop))
    done

    for ownership_key in invalid_frame_returns duplicate_frame_returns \
                         wrong_slice_returns illegal_frame_transitions; do
        p0_ownership_delta=$(counter_delta "$(json_key "$before_p0" "$ownership_key")" \
                                           "$(json_key "$after_p0" "$ownership_key")")
        p1_ownership_delta=$(counter_delta "$(json_key "$before_p1" "$ownership_key")" \
                                           "$(json_key "$after_p1" "$ownership_key")")
        if (( p0_ownership_delta != 0 || p1_ownership_delta != 0 )); then
            echo "frame ownership error during ${wire_size}B phase: $ownership_key " \
                 "port0=$p0_ownership_delta port1=$p1_ownership_delta" >&2
            exit 1
        fi
    done
    if (( malformed_desc != 0 || wrong_owner_slice != 0 || hop_guard_rejects != 0 )); then
        echo "cross-chain ownership error during ${wire_size}B phase: malformed=$malformed_desc wrong_slice=$wrong_owner_slice hop_guard=$hop_guard_rejects" >&2
        exit 1
    fi
    p0_free_frames=$(json_key "$after_p0" free_frames)
    p1_free_frames=$(json_key "$after_p1" free_frames)
    if (( p0_free_frames > 32768 || p1_free_frames > 32768 )); then
        echo "frame allocator exceeded its 32768-frame UMEM slice: " \
             "port0=$p0_free_frames port1=$p1_free_frames" >&2
        exit 1
    fi

    echo "$size,$wire_size,$duration,$p0_gen_packets,$p0_gen_pps,$p0_gen_bps,$p0_gen_errors,$p0_phy_rx,$p0_mgr_rx,$p0_mgr_tx,$p0_tx_pps,$p0_tx_bps,$p0_rx_drop,$p0_tx_drop,$p0_kernel_drop,$p0_kernel_ring_full,$p0_nic_xsk_alloc_err,$p0_nic_out_of_buffer,$p0_nf_rx,$p0_nf_tx,$p0_nf_drop,$p1_gen_packets,$p1_gen_pps,$p1_gen_bps,$p1_gen_errors,$p1_phy_rx,$p1_mgr_rx,$p1_mgr_tx,$p1_tx_pps,$p1_tx_bps,$p1_rx_drop,$p1_tx_drop,$p1_kernel_drop,$p1_kernel_ring_full,$p1_nic_xsk_alloc_err,$p1_nic_out_of_buffer,$p1_copy_rx_fail,$p1_copy_tx_fail,$p1_nf1_rx,$p1_nf1_drop,$p1_nf2_rx,$p1_nf2_drop,$native_chain_length,$p0_nf_min_rx,$p0_nf_max_rx,$p0_nf_total_drop,$onvm_chain_length,$p1_nf_min_rx,$p1_nf_max_rx,$p1_nf_total_drop,$p0_nf_rx_ring_full,$p0_nf_tx_ring_full,$p0_nf_rx_ring_high_water,$p0_nf_tx_ring_high_water,$a2o_enqueued,$a2o_dequeued,$a2o_ring_full,$a2o_import_drops,$o2a_enqueued,$o2a_dequeued,$o2a_ring_full,$o2a_import_drops,$malformed_desc,$wrong_owner_slice,$hop_guard_rejects" >>"$csv"
    echo "wire ${wire_size}B: P0 offered=$p0_gen_pps pps RX=$((p0_mgr_rx * 1000000 / p0_usec)) pps TX=$p0_tx_pps pps pipeline_drops=$((p0_rx_drop+p0_tx_drop+p0_nf_drop)) nic_out_of_buffer=$p0_nic_out_of_buffer; P1 offered=$p1_gen_pps pps RX=$((p1_mgr_rx * 1000000 / p1_usec)) pps TX=$p1_tx_pps pps manager_tx_drops=$p1_tx_drop nic_out_of_buffer=$p1_nic_out_of_buffer"

    for thread in "${selected_threads[@]}"; do
        pg_write "/proc/net/pktgen/kpktgend_${thread}" rem_device_all
    done
    selected_devices=()
done

kill -INT "$manager_pid"
set +e
wait "$manager_pid"
manager_rc=$?
set -e
manager_pid=
printf '%s\n' "$manager_rc" >"$run_dir/manager.exitcode"
(( manager_rc == 0 )) || { echo "manager exited with $manager_rc" >&2; exit 1; }
if [[ -n $restart_service ]]; then
    (( restart_completed == 1 )) || { echo "configured NF restart did not run" >&2; exit 1; }
    grep -Fq "supervised ONVM NF service $restart_service exited; restarting" \
        "$run_dir/manager.stderr" || { echo "missing NF restart evidence" >&2; exit 1; }
    ready_count=$(grep -Fc 'ONVM NF READY:' "$run_dir/manager.stdout")
    (( ready_count >= onvm_chain_length + 1 )) || {
        echo "replacement NF did not report READY" >&2; exit 1;
    }
fi

if ip -details link show dev "$AFXDP_PORT0" | grep -Eq 'prog/xdp|xdp id' ||
   ip -details link show dev "$AFXDP_PORT1" | grep -Eq 'prog/xdp|xdp id'; then
    echo "capacity test leaked an XDP attachment" >&2
    exit 1
fi

summary="$run_dir/capacity-summary.md"
{
    echo "# Combined Manager Capacity Test"
    echo
    echo "- Run: \`$run_id\`"
    echo "- Simultaneous generators: \`$AFXDP_GENERATOR0 -> $AFXDP_PORT0\` and \`$AFXDP_GENERATOR1 -> $AFXDP_PORT1\`"
    echo "- Generator threads: $threads_per_port per link; zero delay; burst $burst"
    echo "- Cross-chain mode: \`$AFXDP_CROSSCHAIN_MODE\` (A2O native $AFXDP_A2O_AFTER_NATIVE -> service $AFXDP_A2O_TARGET_SERVICE; O2A service $AFXDP_O2A_AFTER_SERVICE -> native $AFXDP_O2A_TARGET_NATIVE)"
    if (( validation_mode == 1 )); then
        echo "- Duration: ${duration}s per frame size; manager: validation diagnostics, busy-wait, zero-copy"
    else
        echo "- Duration: ${duration}s per frame size; manager: release, busy-wait, zero-copy"
    fi
    echo
    echo '| Wire frame | P0 offered Mpps | P0 manager RX Mpps | P0 manager TX Mpps | P0 TX Gb/s* | P0 pipeline drops | P0 NIC out-of-buffer | P1 offered Mpps | P1 manager RX Mpps | P1 manager TX Mpps | P1 TX Gb/s* | P1 TX drops | P1 NIC out-of-buffer |'
    echo '|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|'
    awk -F, 'NR>1 {p0d=$13+$14+$21;
        printf "| %s | %.3f | %.3f | %.3f | %.3f | %d | %d | %.3f | %.3f | %.3f | %.3f | %d | %d |\n",$2,$5/1e6,$9/$3/1e6,$11/1e6,$12/1e9,p0d,$18,$23/1e6,$27/$3/1e6,$29/1e6,$30/1e9,$32,$36}' "$csv"
    echo
    echo '\* Manager bit rate uses AF_XDP descriptor bytes and excludes Ethernet FCS/preamble/IFG.'
    echo
    awk -F, 'NR>1 {if($11>p0pps){p0pps=$11;p0ps=$2} if($12>p0bps){p0bps=$12;p0bs=$2}
                      if($29>p1pps){p1pps=$29;p1ps=$2} if($30>p1bps){p1bps=$30;p1bs=$2}}
        END {printf "- Port 0 maximum observed: %.3f Mpps (%s-byte wire frames), %.3f Gb/s (%s-byte wire frames).\n",p0pps/1e6,p0ps,p0bps/1e9,p0bs;
             printf "- Port 1 maximum observed: %.3f Mpps (%s-byte wire frames), %.3f Gb/s (%s-byte wire frames).\n",p1pps/1e6,p1ps,p1bps/1e9,p1bs}' "$csv"
    echo
    echo 'A zero-drop row is a lower bound if the generator did not exceed manager capacity. A row with sustained offered traffic above manager TX and corresponding RX/TX/NF/kernel drops identifies saturation. Inspect the CSV and per-frame raw files before calling a value the absolute manager ceiling.'
} >"$summary"

echo "capacity test complete: $run_dir"
cat "$summary"
