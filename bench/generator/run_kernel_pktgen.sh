#!/usr/bin/env bash
set -euo pipefail

generator_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$generator_dir/../.." && pwd)
# shellcheck source=../common/lib.sh
source "$repo_dir/bench/common/lib.sh"
bench_load_config "$repo_dir"
bench_require_root

frame_size=${FRAME_SIZE:-64}
packet_count=${PACKET_COUNT:-10000}
rate_pps=${RATE_PPS:-20000}
output=${OUTPUT_DIR:-"$repo_dir/bench/results/kernel-pktgen-$(date -u +%Y%m%dT%H%M%SZ)"}

[[ $frame_size =~ ^[0-9]+$ && $frame_size -ge 64 && $frame_size -le 1518 ]] || {
    echo "FRAME_SIZE must be 64..1518 bytes including FCS" >&2; exit 64;
}
[[ $packet_count =~ ^[0-9]+$ && $packet_count -gt 0 ]] || {
    echo "PACKET_COUNT must be positive" >&2; exit 64;
}
[[ $rate_pps =~ ^[0-9]+$ && $rate_pps -gt 0 ]] || {
    echo "RATE_PPS must be positive" >&2; exit 64;
}

mkdir -p "$output"
pktgen_size=$((frame_size - 4))
loaded_here=0
running=0
start_pid=
threads=()
devices=()

cleanup() {
    local rc=$?
    set +e
    if [[ $running -eq 1 && -w /proc/net/pktgen/pgctrl ]]; then
        printf '%s\n' stop >/proc/net/pktgen/pgctrl
    fi
    [[ -n ${start_pid:-} ]] && wait "$start_pid" 2>/dev/null
    local cpu
    for cpu in "${threads[@]}"; do
        [[ -w /proc/net/pktgen/kpktgend_$cpu ]] &&
            printf '%s\n' rem_device_all >"/proc/net/pktgen/kpktgend_$cpu"
    done
    [[ $loaded_here -eq 1 ]] && modprobe -r pktgen 2>/dev/null
    if [[ -n ${SUDO_UID:-} && -d $output ]]; then
        chown -R "$SUDO_UID:${SUDO_GID:-$SUDO_UID}" "$output" 2>/dev/null
    fi
    trap - EXIT INT TERM
    exit "$rc"
}
trap cleanup EXIT INT TERM

if [[ ! -d /proc/net/pktgen ]]; then
    modprobe pktgen
    loaded_here=1
fi

cpu0=${GEN_BENCH_CPUS%%[-,]*}
cpu1=$((cpu0 + 1))
threads=("$cpu0" "$cpu1")
devices=("$GEN_AF_XDP" "$GEN_DPDK")

for thread_file in /proc/net/pktgen/kpktgend_*; do
    if grep -Eq '^(Running|Stopped):[[:space:]]*[^[:space:]]' "$thread_file"; then
        echo "refusing to share active pktgen state: $thread_file" >&2
        exit 1
    fi
done
for cpu in "${threads[@]}"; do
    [[ -w /proc/net/pktgen/kpktgend_$cpu ]] || {
        echo "pktgen thread unavailable: kpktgend_$cpu" >&2; exit 1;
    }
done
for iface in "${devices[@]}"; do
    [[ -d /sys/class/net/$iface ]] || { echo "missing interface: $iface" >&2; exit 1; }
    [[ ! -e /proc/net/pktgen/$iface ]] || {
        echo "refusing to reuse existing pktgen device: $iface" >&2; exit 1;
    }
done

before0=$(cat "/sys/class/net/$DUT_AF_XDP/statistics/rx_packets")
before1=$(cat "/sys/class/net/$DUT_DPDK/statistics/rx_packets")

for index in 0 1; do
    cpu=${threads[$index]}
    iface=${devices[$index]}
    thread_file="/proc/net/pktgen/kpktgend_$cpu"
    printf '%s\n' rem_device_all >"$thread_file"
    printf 'add_device %s\n' "$iface" >"$thread_file"
    dev_file="/proc/net/pktgen/$iface"
    [[ -w $dev_file ]] || { echo "missing pktgen device: $dev_file" >&2; exit 1; }
    printf 'count %s\n' "$packet_count" >"$dev_file"
    printf '%s\n' 'clone_skb 0' >"$dev_file"
    printf 'pkt_size %s\n' "$pktgen_size" >"$dev_file"
    printf 'ratep %s\n' "$rate_pps" >"$dev_file"
done
printf 'dst_mac %s\n' "$(cat "/sys/class/net/$DUT_AF_XDP/address")" \
    >"/proc/net/pktgen/$GEN_AF_XDP"
printf 'dst_mac %s\n' "$(cat "/sys/class/net/$DUT_DPDK/address")" \
    >"/proc/net/pktgen/$GEN_DPDK"

printf '%s\n' start >/proc/net/pktgen/pgctrl &
start_pid=$!
running=1
wait "$start_pid"
start_pid=
running=0

cat "/proc/net/pktgen/$GEN_AF_XDP" >"$output/pktgen-afxdp.result"
cat "/proc/net/pktgen/$GEN_DPDK" >"$output/pktgen-dpdk.result"
grep -Fq 'Result: OK:' "$output/pktgen-afxdp.result"
grep -Fq 'Result: OK:' "$output/pktgen-dpdk.result"

after0=$(cat "/sys/class/net/$DUT_AF_XDP/statistics/rx_packets")
after1=$(cat "/sys/class/net/$DUT_DPDK/statistics/rx_packets")
delta0=$((after0 - before0))
delta1=$((after1 - before1))
((delta0 > 0 && delta1 > 0)) || {
    echo "DUT RX counters did not increase on both ports: $delta0 $delta1" >&2; exit 1;
}

python3 - "$output/generator.json" "$frame_size" "$packet_count" "$rate_pps" \
    "$delta0" "$delta1" <<'PY'
import json
import pathlib
import sys

path, size, count, rate, delta0, delta1 = sys.argv[1:]
payload = {
    "generator": "kernel-pktgen",
    "frame_size": int(size),
    "packet_count_per_port": int(count),
    "rate_pps_per_port": int(rate),
    "dut_rx_delta": {"af_xdp": int(delta0), "dpdk": int(delta1)},
}
pathlib.Path(path).write_text(
    json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
PY

echo "kernel-pktgen PASS: DUT RX deltas $DUT_AF_XDP=$delta0 $DUT_DPDK=$delta1"
echo "results: $output"
