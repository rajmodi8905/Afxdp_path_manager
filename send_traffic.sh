#!/usr/bin/env bash
set -euo pipefail

duration=${DURATION:-10}
packet_size=${PKT_SIZE:-60}
burst=${BURST:-32}
manager_log=${MANAGER_LOG:-/tmp/afxdp-combined-manager.log}
requested_chain_size=${CHAIN_SIZE:-}

if [[ ${EUID} -ne 0 ]]; then
    exec sudo env \
        DURATION="$duration" \
        PKT_SIZE="$packet_size" \
        BURST="$burst" \
        MANAGER_LOG="$manager_log" \
        CHAIN_SIZE="$requested_chain_size" \
        "$0" "$@"
fi

repo_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
run_id=$(date -u +%Y%m%dT%H%M%SZ)
result_dir="$repo_dir/logs/stage-9/manual-traffic-$run_id"
mkdir -p "$result_dir"

generator0=enp193s0f0np0
generator1=enp193s0f1np1
dut0=enp129s0f0np0
dut1=enp129s0f1np1

cpu0=16
cpu1=20

thread0="/proc/net/pktgen/kpktgend_$cpu0"
thread1="/proc/net/pktgen/kpktgend_$cpu1"

device0="$generator0@$cpu0"
device1="$generator1@$cpu1"

loaded_pktgen=0
pktgen_running=0
pktgen_pid=""

cleanup() {
    set +e

    # If traffic is still running because the script was interrupted,
    # stop pktgen before removing the devices.
    if [[ $pktgen_running -eq 1 && -w /proc/net/pktgen/pgctrl ]]; then
        printf '%s\n' stop >/proc/net/pktgen/pgctrl 2>/dev/null || true
    fi

    if [[ -n $pktgen_pid ]]; then
        wait "$pktgen_pid" 2>/dev/null || true
    fi

    if [[ -w $thread0 ]]; then
        printf '%s\n' rem_device_all >"$thread0"
    fi

    if [[ -w $thread1 ]]; then
        printf '%s\n' rem_device_all >"$thread1"
    fi

    if [[ $loaded_pktgen -eq 1 ]]; then
        modprobe -r pktgen 2>/dev/null || true
    fi

    if [[ -n ${SUDO_UID:-} ]]; then
        chown -R "$SUDO_UID:${SUDO_GID:-$SUDO_UID}" \
            "$result_dir" 2>/dev/null || true
    fi
}

trap cleanup EXIT INT TERM

latest_json() {
    local marker=$1
    grep -F "$marker" "$manager_log" | tail -n 1
}

json_value() {
    local line=$1
    local key=$2
    local value

    value=$(sed -nE \
        "s/.*\"$key\":([0-9]+).*/\\1/p" <<<"$line")

    printf '%s\n' "${value:-0}"
}

counter_delta() {
    local before=${1:-0}
    local after=${2:-0}

    printf '%s\n' "$((after >= before ? after - before : 0))"
}

nic_value() {
    local file=$1
    local key=$2
    local value

    value=$(awk -F: -v wanted="$key" '
        {
            name=$1
            gsub(/[[:space:]]/, "", name)
        }
        name==wanted {
            value=$2
            gsub(/[[:space:]]/, "", value)
            print value
            exit
        }
    ' "$file")

    printf '%s\n' "${value:-0}"
}

configure_device() {
    local device=$1
    local destination_mac=$2
    local source_ip=$3
    local destination_ip=$4
    local file="/proc/net/pktgen/$device"

    # count 0 = transmit indefinitely until pgctrl receives "stop"
    printf '%s\n' 'count 0' >"$file"

    printf '%s\n' 'clone_skb 0' >"$file"
    printf 'pkt_size %s\n' "$packet_size" >"$file"
    printf '%s\n' 'delay 0' >"$file"
    printf 'burst %s\n' "$burst" >"$file"
    printf '%s\n' 'flag NO_TIMESTAMP' >"$file"

    printf '%s\n' 'queue_map_min 0' >"$file"
    printf '%s\n' 'queue_map_max 0' >"$file"

    printf 'dst_mac %s\n' "$destination_mac" >"$file"

    printf 'src_min %s\n' "$source_ip" >"$file"
    printf 'src_max %s\n' "$source_ip" >"$file"

    printf 'dst_min %s\n' "$destination_ip" >"$file"
    printf 'dst_max %s\n' "$destination_ip" >"$file"
}

parse_pktgen_result() {
    awk '
        /Result: OK:/ {
            usec=$3
            sub(/\(.*/, "", usec)
            packets=$5
        }

        /pps .*bps/ {
            pps=$1
            sub(/pps$/, "", pps)

            bps=$3
            gsub(/[()]/, "", bps)
            sub(/bps$/, "", bps)

            errors=$5
        }

        END {
            printf "%s %s %s %s %s\n",
                packets+0,
                pps+0,
                bps+0,
                errors+0,
                usec+0
        }
    ' "$1"
}

# ---------------------------------------------------------------------------
# Validate inputs
# ---------------------------------------------------------------------------

if [[ ! $duration =~ ^[0-9]+$ || $duration -le 0 ]]; then
    echo "DURATION must be a positive integer" >&2
    exit 64
fi

if [[ ! $packet_size =~ ^[0-9]+$ ||
      $packet_size -lt 60 ||
      $packet_size -gt 1020 ]]; then
    echo "PKT_SIZE must be between 60 and 1020" >&2
    exit 64
fi

if [[ ! $burst =~ ^[0-9]+$ || $burst -le 0 ]]; then
    echo "BURST must be a positive integer" >&2
    exit 64
fi

# ---------------------------------------------------------------------------
# Load pktgen
# ---------------------------------------------------------------------------

if [[ ! -d /proc/net/pktgen ]]; then
    modprobe pktgen
    loaded_pktgen=1
fi

if [[ ! -w $thread0 || ! -w $thread1 ]]; then
    echo "pktgen did not create $thread0 and $thread1" >&2
    exit 1
fi

# ---------------------------------------------------------------------------
# Detect manager statistics
# ---------------------------------------------------------------------------

manager_stats=0
chain_size=$requested_chain_size

if [[ -r $manager_log ]]; then
    detected_chain_size=$(
        sed -n 's/^onvm_chain_length=//p' "$manager_log" |
            tail -n 1
    )

    if [[ $detected_chain_size =~ ^[23]$ ]] &&
       grep -Fq '"port":"port0"' "$manager_log" &&
       grep -Fq '"port":"port1"' "$manager_log"; then

        chain_size=$detected_chain_size
        manager_stats=1
    fi
fi

if [[ $manager_stats -eq 0 ]]; then
    echo "Manager JSON log not found at $manager_log; pktgen and NIC results will still be shown."
    echo "Use the documented manager launch command to add manager/NF deltas."
fi

# ---------------------------------------------------------------------------
# Capture manager counters before traffic
# ---------------------------------------------------------------------------

declare -a native_rx_before
declare -a native_tx_before
declare -a native_drop_before

declare -a onvm_rx_before
declare -a onvm_tx_before
declare -a onvm_drop_before

if [[ $manager_stats -eq 1 ]]; then
    sleep 3

    before_port0=$(latest_json '"port":"port0"')
    before_port1=$(latest_json '"port":"port1"')

    for ((nf=0; nf<chain_size; nf++)); do
        line=$(latest_json "\"native_nf\":$nf")

        native_rx_before[$nf]=$(
            json_value "$line" rx_packets
        )

        native_tx_before[$nf]=$(
            json_value "$line" tx_packets
        )

        native_drop_before[$nf]=$(
            json_value "$line" drops
        )
    done

    for ((nf=1; nf<=chain_size; nf++)); do
        line=$(latest_json "\"onvm_nf\":$nf")

        onvm_rx_before[$nf]=$(
            json_value "$line" rx_packets
        )

        onvm_tx_before[$nf]=$(
            json_value "$line" tx_packets
        )

        rx_drop=$(json_value "$line" rx_drops)
        tx_drop=$(json_value "$line" tx_drops)

        onvm_drop_before[$nf]=$((rx_drop + tx_drop))
    done
fi

# ---------------------------------------------------------------------------
# Capture NIC counters before traffic
# ---------------------------------------------------------------------------

ethtool -S "$dut0" >"$result_dir/port0-nic-before"
ethtool -S "$dut1" >"$result_dir/port1-nic-before"

# ---------------------------------------------------------------------------
# Configure pktgen
# ---------------------------------------------------------------------------

printf '%s\n' rem_device_all >"$thread0"
printf '%s\n' rem_device_all >"$thread1"

printf 'add_device %s\n' "$device0" >"$thread0"
printf 'add_device %s\n' "$device1" >"$thread1"

configure_device \
    "$device0" \
    "$(cat "/sys/class/net/$dut0/address")" \
    198.18.0.1 \
    198.18.0.2

configure_device \
    "$device1" \
    "$(cat "/sys/class/net/$dut1/address")" \
    198.18.1.1 \
    198.18.1.2

cat "/proc/net/pktgen/$device0" \
    >"$result_dir/pktgen0-configured"

cat "/proc/net/pktgen/$device1" \
    >"$result_dir/pktgen1-configured"

# ---------------------------------------------------------------------------
# Run continuous traffic for DURATION seconds
# ---------------------------------------------------------------------------

printf \
    'Sending continuously for %s seconds: %s-byte packets (%s-byte wire frames) on both ports...\n' \
    "$duration" \
    "$packet_size" \
    "$((packet_size + 4))"

#
# count=0 means pktgen will not stop by itself.
#
# Writing "start" to pgctrl therefore blocks until another process writes
# "stop". Start it in the background, sleep for exactly DURATION seconds,
# then stop it.
#
printf '%s\n' start >/proc/net/pktgen/pgctrl &
pktgen_pid=$!
pktgen_running=1

sleep "$duration"

printf '%s\n' stop >/proc/net/pktgen/pgctrl

wait "$pktgen_pid" || true

pktgen_pid=""
pktgen_running=0

# ---------------------------------------------------------------------------
# Save pktgen results
# ---------------------------------------------------------------------------

cat "/proc/net/pktgen/$device0" \
    >"$result_dir/pktgen0-result"

cat "/proc/net/pktgen/$device1" \
    >"$result_dir/pktgen1-result"

grep -Fq 'Result: OK:' "$result_dir/pktgen0-result"
grep -Fq 'Result: OK:' "$result_dir/pktgen1-result"

# ---------------------------------------------------------------------------
# Capture manager counters after traffic
# ---------------------------------------------------------------------------

if [[ $manager_stats -eq 1 ]]; then
    sleep 3

    after_port0=$(latest_json '"port":"port0"')
    after_port1=$(latest_json '"port":"port1"')
else
    sleep 1
fi

# ---------------------------------------------------------------------------
# Capture NIC counters after traffic
# ---------------------------------------------------------------------------

ethtool -S "$dut0" >"$result_dir/port0-nic-after"
ethtool -S "$dut1" >"$result_dir/port1-nic-after"

# ---------------------------------------------------------------------------
# Parse pktgen output
# ---------------------------------------------------------------------------

read -r \
    p0_packets \
    p0_pps \
    p0_bps \
    p0_errors \
    p0_usec < <(
        parse_pktgen_result "$result_dir/pktgen0-result"
    )

read -r \
    p1_packets \
    p1_pps \
    p1_bps \
    p1_errors \
    p1_usec < <(
        parse_pktgen_result "$result_dir/pktgen1-result"
    )

# ---------------------------------------------------------------------------
# NIC deltas
# ---------------------------------------------------------------------------

p0_nic_rx=$(
    counter_delta \
        "$(nic_value \
            "$result_dir/port0-nic-before" \
            rx_packets_phy)" \
        "$(nic_value \
            "$result_dir/port0-nic-after" \
            rx_packets_phy)"
)

p0_nic_tx=$(
    counter_delta \
        "$(nic_value \
            "$result_dir/port0-nic-before" \
            tx_packets_phy)" \
        "$(nic_value \
            "$result_dir/port0-nic-after" \
            tx_packets_phy)"
)

p1_nic_rx=$(
    counter_delta \
        "$(nic_value \
            "$result_dir/port1-nic-before" \
            rx_packets_phy)" \
        "$(nic_value \
            "$result_dir/port1-nic-after" \
            rx_packets_phy)"
)

p1_nic_tx=$(
    counter_delta \
        "$(nic_value \
            "$result_dir/port1-nic-before" \
            tx_packets_phy)" \
        "$(nic_value \
            "$result_dir/port1-nic-after" \
            tx_packets_phy)"
)

# ---------------------------------------------------------------------------
# Manager deltas
# ---------------------------------------------------------------------------

if [[ $manager_stats -eq 1 ]]; then

    p0_mgr_rx=$(
        counter_delta \
            "$(json_value "$before_port0" rx_packets)" \
            "$(json_value "$after_port0" rx_packets)"
    )

    p0_mgr_tx=$(
        counter_delta \
            "$(json_value "$before_port0" tx_packets)" \
            "$(json_value "$after_port0" tx_packets)"
    )

    p0_mgr_drop=$((
        $(counter_delta \
            "$(json_value "$before_port0" rx_dropped)" \
            "$(json_value "$after_port0" rx_dropped)") +
        $(counter_delta \
            "$(json_value "$before_port0" tx_dropped)" \
            "$(json_value "$after_port0" tx_dropped)")
    ))

    p1_mgr_rx=$(
        counter_delta \
            "$(json_value "$before_port1" rx_packets)" \
            "$(json_value "$after_port1" rx_packets)"
    )

    p1_mgr_tx=$(
        counter_delta \
            "$(json_value "$before_port1" tx_packets)" \
            "$(json_value "$after_port1" tx_packets)"
    )

    p1_mgr_drop=$((
        $(counter_delta \
            "$(json_value "$before_port1" rx_dropped)" \
            "$(json_value "$after_port1" rx_dropped)") +
        $(counter_delta \
            "$(json_value "$before_port1" tx_dropped)" \
            "$(json_value "$after_port1" tx_dropped)")
    ))

else
    p0_mgr_rx=N/A
    p0_mgr_tx=N/A
    p0_mgr_drop=N/A

    p1_mgr_rx=N/A
    p1_mgr_tx=N/A
    p1_mgr_drop=N/A
fi

# ---------------------------------------------------------------------------
# Print result summary
# ---------------------------------------------------------------------------

chain_label=${chain_size:-unknown}

printf \
    '\nCombined traffic result (%s-NF chains, %s-byte wire frames, %ss duration)\n' \
    "$chain_label" \
    "$((packet_size + 4))" \
    "$duration"

printf \
    '%-6s %12s %12s %12s %12s %12s %12s %12s %12s\n' \
    Port \
    OfferedPkts \
    OfferedPps \
    OfferedGbps \
    ManagerRX \
    ManagerTX \
    ManagerDrops \
    NIC_RX \
    NIC_TX

printf \
    '%-6s %12s %12s %12.3f %12s %12s %12s %12s %12s\n' \
    P0 \
    "$p0_packets" \
    "$p0_pps" \
    "$(awk -v b="$p0_bps" 'BEGIN{print b/1e9}')" \
    "$p0_mgr_rx" \
    "$p0_mgr_tx" \
    "$p0_mgr_drop" \
    "$p0_nic_rx" \
    "$p0_nic_tx"

printf \
    '%-6s %12s %12s %12.3f %12s %12s %12s %12s %12s\n' \
    P1 \
    "$p1_packets" \
    "$p1_pps" \
    "$(awk -v b="$p1_bps" 'BEGIN{print b/1e9}')" \
    "$p1_mgr_rx" \
    "$p1_mgr_tx" \
    "$p1_mgr_drop" \
    "$p1_nic_rx" \
    "$p1_nic_tx"

printf \
    'Pktgen errors: P0=%s P1=%s; measured durations: P0=%sus P1=%sus\n' \
    "$p0_errors" \
    "$p1_errors" \
    "$p0_usec" \
    "$p1_usec"

# ---------------------------------------------------------------------------
# Per-NF statistics
# ---------------------------------------------------------------------------

if [[ $manager_stats -eq 1 ]]; then

    printf '\nNative AF_XDP NF deltas\n'

    printf \
        '%-8s %12s %12s %12s\n' \
        NF \
        RX \
        TX \
        Drops

    for ((nf=0; nf<chain_size; nf++)); do
        line=$(latest_json "\"native_nf\":$nf")

        printf \
            'NF%-6s %12s %12s %12s\n' \
            "$((nf + 1))" \
            "$(counter_delta \
                "${native_rx_before[$nf]}" \
                "$(json_value "$line" rx_packets)")" \
            "$(counter_delta \
                "${native_tx_before[$nf]}" \
                "$(json_value "$line" tx_packets)")" \
            "$(counter_delta \
                "${native_drop_before[$nf]}" \
                "$(json_value "$line" drops)")"
    done

    printf '\nONVM NF deltas\n'

    printf \
        '%-8s %12s %12s %12s\n' \
        NF \
        RX \
        TX \
        Drops

    for ((nf=1; nf<=chain_size; nf++)); do
        line=$(latest_json "\"onvm_nf\":$nf")

        rx_drop=$(json_value "$line" rx_drops)
        tx_drop=$(json_value "$line" tx_drops)

        printf \
            'NF%-6s %12s %12s %12s\n' \
            "$nf" \
            "$(counter_delta \
                "${onvm_rx_before[$nf]}" \
                "$(json_value "$line" rx_packets)")" \
            "$(counter_delta \
                "${onvm_tx_before[$nf]}" \
                "$(json_value "$line" tx_packets)")" \
            "$(counter_delta \
                "${onvm_drop_before[$nf]}" \
                "$((rx_drop + tx_drop))")"
    done
fi

printf '\nRaw results: %s\n' "$result_dir"