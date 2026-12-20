#!/usr/bin/env bash
set -euo pipefail
umask 022
source_repo=$(cd "$(dirname "$0")/../.." && pwd)
repo=${XPM_HARNESS:-"$source_repo"}
results=${XPM_RESULTS:-"$source_repo/bench/results"}
root=${XPM_CAMPAIGN:-"$results/sigmetrics2027-remaining"}
inputs="$results/p5-deployment/inputs"
out="$root/e1/qualification/linux-$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$(dirname "$out")"
mkdir "$out"
export BENCH_CONFIG="$inputs/paired.env"
source "$BENCH_CONFIG"
cd "$repo"
exec 9>>"$results/.paper-hardware.lock"
flock -n 9
adapter_results="${XPM_ADAPTER_HARNESS:-$repo}/bench/results"
mkdir -p "$adapter_results"
adapter_lock="$(realpath "$adapter_results")/.paper-hardware.lock"
if [[ $adapter_lock != "$(realpath "$results")/.paper-hardware.lock" ]]; then
    exec 8>>"$adapter_lock"
    flock -n 8
fi
default_routes=$(ip -o route show default)
for dev in "$DUT_DPDK" "$DUT_AF_XDP" "$GEN_DPDK" "$GEN_AF_XDP"; do
    if [[ " $default_routes " == *" dev $dev "* ]] || ip -d link show dev "$dev" | grep -Eq 'prog/xdp|xdpgeneric|xdpdrv'; then
        echo "Existing XDP or management route on $dev" >&2
        exit 1
    fi
done
if pgrep -x 'onvm_mgr|onvm_mgr_combin|bench_capacityg|iperf3' >/dev/null; then
    echo 'Benchmark processes are present' >&2
    exit 1
fi
if ip netns list | grep -qw xpmcoex; then
    echo 'Coexistence namespace already exists' >&2
    exit 1
fi
server_pid=
restore() {
    status=$?
    trap - EXIT
    if [[ -n $server_pid ]]; then
        kill -TERM "$server_pid" 2>/dev/null || true
        wait "$server_pid" || true
    fi
    if [[ -f $out/net/coexist-net.json ]]; then
        bash bench/p5/coexist_net.sh restore --state "$out/net" >"$out/restore.log" 2>&1 || status=1
    fi
    [[ $default_routes == "$(ip -o route show default)" ]] || status=1
    printf '%s\n' "$status" >"$out/exit-status"
    printf '%s\n' "$out"
    exit "$status"
}
trap restore EXIT
bash bench/p5/coexist_net.sh setup --pair dpdk --tcp-queue 23 --state "$out/net" >"$out/setup.log" 2>&1
bash bench/p5/coexist_net.sh verify --state "$out/net" >>"$out/setup.log" 2>&1
get_stats() {
    ethtool -S "$DUT_DPDK" | awk '$1 ~ /^rx[01]_(packets|xsk_packets|xdp_drop|xsk_xdp_drop):$/ || $1 == "rx_out_of_buffer:"'
}
for queue in 0 1; do
    raw="$out/Q$queue"
    mkdir "$raw"
    ethtool -N "$DUT_DPDK" delete 200
    ethtool -N "$DUT_DPDK" flow-type tcp4 dst-ip 10.77.0.1 dst-port 5201 action "$queue" loc 200
    ethtool -n "$DUT_DPDK" >"$raw/steering.txt"
    grep -q "Action: Direct to queue $queue" "$raw/steering.txt"
    ethtool -l "$DUT_DPDK" >"$raw/channels.txt"
    cp /proc/interrupts "$raw/interrupts-before.txt"
    get_stats >"$raw/counters-before.txt"
    taskset -c 23 iperf3 -s -1 -B 10.77.0.1 -p 5201 -J >"$raw/iperf-server.json" 2>"$raw/server-stderr.txt" &
    server_pid=$!
    sleep 0.5
    timeout 18 ip netns exec xpmcoex taskset -c 15 iperf3 -c 10.77.0.1 -B 10.77.0.2 -p 5201 -P 1 -O 1 -t 3 -J >"$raw/iperf-client.json"
    wait "$server_pid"
    server_pid=
    get_stats >"$raw/counters-after.txt"
    cp /proc/interrupts "$raw/interrupts-after.txt"
    python3 - "$raw" "$queue" <<'PY'
from pathlib import Path
import json
import sys

root, queue = Path(sys.argv[1]), int(sys.argv[2])
def stats(name):
    return {key.removesuffix(":"): int(value) for key, value in
            (line.split() for line in (root / name).read_text().splitlines())}
before = stats("counters-before.txt")
after = stats("counters-after.txt")
delta = {k: after[k] - v for k, v in before.items()}
iperf = json.loads((root / "iperf-server.json").read_text())
receiver = iperf["end"]["sum_received"]
goodput = receiver["bits_per_second"] / 1e6
target = delta[f"rx{queue}_packets"]
other = delta[f"rx{1-queue}_packets"]
qualified = target > 1000 and 0 <= other <= max(20, target * 0.001)
(root / "qualification.json").write_text(json.dumps(dict(queue=queue,
    receiver_mbps=goodput, delta=delta, qualified=qualified), indent=2) + "\n")
print(f"Q{queue}: {goodput:.3f} Mbps, {target} target and {other} other RX packets", flush=True)
if not qualified:
    sys.exit("TCP queue placement unverified")
PY
done
