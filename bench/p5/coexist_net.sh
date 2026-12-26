#!/usr/bin/env bash
# ROOT STEP (P5 experiment E4): Linux TCP path between the generator side and
# the DUT kernel stack on the testbed, with exact setup and restore.
#
#   coexist_net.sh setup   --pair dpdk|af_xdp --state DIR [--tcp-queue CPU]
#   coexist_net.sh restore --state DIR
#   coexist_net.sh verify  --state DIR          (read-only checks)
#
# amma hosts the DUT and the generator NICs in one kernel, so two addresses
# in the root namespace would be routed over loopback. The generator end
# therefore lives in network namespace xpmcoex, on a macvlan child of the
# generator-side kernel netdev (GEN_DPDK or GEN_AF_XDP). The physical netdev
# itself stays in the root namespace: the mlx5 PMD of the running DPDK
# generator finds its port through that netdev, and the macvlan's own MAC is
# outside the PMD's unicast filter when the generator's transmit port is not
# promiscuous (capacitygen --promiscuous rx). The DUT end is the DUT kernel
# netdev of the same cable (DUT_DPDK or DUT_AF_XDP), where the manager's XDP
# program passes the configured TCP port (BENCH_XDP_PASS=tcp:5201).
#
# --tcp-queue CPU (queue separation): the DUT netdev gets a second channel and
# an n-tuple rule steers tcp4 to DUT_IP:5201 into queue 1 (queue-1 IRQ on CPU,
# which must lie in DUT_BENCH_CPUS), while the manager's zero-copy XSK and
# all other traffic keep queue 0; see bench/p5/tcp_queue.py. Its snapshot is
# written before the first change and `restore` undoes and reads it back.
#
# Static neighbour entries replace ARP in both directions. Nothing here
# touches the management NIC, routes other than the /30 on-link route,
# sysctls, the generator netdev's own addresses, or any other namespace.
set -euo pipefail
script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../.." && pwd)
config=${BENCH_CONFIG:-"$repo_dir/bench/config/amma.env"}
# shellcheck source=../config/amma.env
source "$config"
NETNS=xpmcoex
CHILD=xpmcoex0
DUT_IP=10.77.0.1
GEN_IP=10.77.0.2
PREFIX=30
MANAGEMENT=enp68s0f0np0

command=${1:-}; shift || true
pair=; state=; tcp_cpu=
while (($#)); do
    case $1 in
        --pair) pair=${2:?}; shift 2 ;;
        --tcp-queue) tcp_cpu=${2:?}; shift 2 ;;
        --state) state=${2:?}; shift 2 ;;
        *) echo "unknown option: $1" >&2; exit 64 ;;
    esac
done
[[ -n $state ]] || { echo "--state DIR required" >&2; exit 64; }
[[ $EUID -eq 0 || $command == verify ]] || { echo "coexist_net.sh $command is a root step" >&2; exit 77; }

record() { printf '%s\n' "$*" >>"$state/coexist-net.log"; }
tcp_queue=(python3 -I "$script_dir/tcp_queue.py")
in_dut_set() {
    python3 -I -c '
import sys
cpus = set()
for part in sys.argv[2].split(","):
    lo, _, hi = part.partition("-")
    cpus.update(range(int(lo), int(hi or lo) + 1))
sys.exit(0 if int(sys.argv[1]) in cpus else 1)' "$1" "$DUT_BENCH_CPUS"
}

case $command in
setup)
    case $pair in
        dpdk) gen=$GEN_DPDK dut=$DUT_DPDK ;;
        af_xdp) gen=$GEN_AF_XDP dut=$DUT_AF_XDP ;;
        *) echo "--pair dpdk|af_xdp required" >&2; exit 64 ;;
    esac
    for dev in "$gen" "$dut"; do
        [[ $dev != "$MANAGEMENT" ]] || { echo "refusing the management NIC" >&2; exit 1; }
    done
    if [[ -n $tcp_cpu ]]; then
        [[ $tcp_cpu =~ ^[0-9]+$ ]] || { echo "--tcp-queue needs a CPU number" >&2; exit 64; }
        # measure_point.py rejects DUT NIC IRQs outside the measured CPU set.
        in_dut_set "$tcp_cpu" || { echo "--tcp-queue CPU $tcp_cpu lies outside DUT_BENCH_CPUS=$DUT_BENCH_CPUS" >&2; exit 64; }
        case $pair in dpdk) dut_pci=$DUT_DPDK_PCI ;; af_xdp) dut_pci=$DUT_AF_XDP_PCI ;; esac
    fi
    mkdir -p "$state"
    [[ ! -e $state/coexist-net.json ]] || { echo "state exists; restore first: $state" >&2; exit 1; }
    ip netns list | grep -w "$NETNS" >/dev/null && { echo "namespace $NETNS already exists" >&2; exit 1; }
    ip -o addr show | grep -w "$DUT_IP" >/dev/null && { echo "$DUT_IP already assigned" >&2; exit 1; }
    ip -o route show | grep "^10\.77\.0\." >/dev/null && { echo "a 10.77.0.0 route already exists" >&2; exit 1; }
    dut_mac=$(cat "/sys/class/net/$dut/address")
    # Record intent before each change so restore can undo a partial setup.
    printf '{"pair":"%s","generator_netdev":"%s","dut_netdev":"%s","netns":"%s","child":"%s","dut_ip":"%s","generator_ip":"%s","prefix":%s,"dut_mac":"%s"}\n' \
        "$pair" "$gen" "$dut" "$NETNS" "$CHILD" "$DUT_IP" "$GEN_IP" "$PREFIX" "$dut_mac" >"$state/coexist-net.json"
    ip -details link show dev "$gen" >"$state/generator-link-before.txt"
    ip -details addr show dev "$dut" >"$state/dut-addr-before.txt"
    ip route show >"$state/routes-before.txt"
    if [[ -n $tcp_cpu ]]; then
        # Writes tcp-queue.json before changing the NIC and undoes a failed setup itself.
        record "tcp queue on $dut (queue 1, IRQ CPU $tcp_cpu)"
        "${tcp_queue[@]}" setup --iface "$dut" --pci "$dut_pci" --cpu "$tcp_cpu" --state "$state"
    fi
    record "netns add $NETNS"
    ip netns add "$NETNS"
    record "macvlan $CHILD on $gen"
    ip link add link "$gen" name "$CHILD" type macvlan mode private
    ip link set "$CHILD" netns "$NETNS"
    ip -n "$NETNS" link set lo up
    ip -n "$NETNS" addr add "$GEN_IP/$PREFIX" dev "$CHILD"
    ip -n "$NETNS" link set "$CHILD" up
    child_mac=$(ip -n "$NETNS" -o link show dev "$CHILD" | sed -n 's/.*link\/ether \([0-9a-f:]*\).*/\1/p')
    [[ $child_mac =~ ^([0-9a-f]{2}:){5}[0-9a-f]{2}$ ]] || { echo "cannot read macvlan MAC" >&2; exit 1; }
    printf '%s\n' "$child_mac" >"$state/child-mac.txt"
    record "dut addr $DUT_IP/$PREFIX on $dut"
    ip addr add "$DUT_IP/$PREFIX" dev "$dut"
    record "neighbours"
    ip neigh replace "$GEN_IP" lladdr "$child_mac" dev "$dut" nud permanent
    ip -n "$NETNS" neigh replace "$DUT_IP" lladdr "$dut_mac" dev "$CHILD" nud permanent
    ip route show >"$state/routes-after-setup.txt"
    echo "coexistence path ready: netns $NETNS $GEN_IP ($child_mac on $gen) <-> $DUT_IP ($dut)"
    ;;
restore)
    [[ -r $state/coexist-net.json ]] || { echo "nothing to restore in $state"; exit 0; }
    dut=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["dut_netdev"])' "$state/coexist-net.json")
    status=0
    ip neigh del "$GEN_IP" dev "$dut" 2>/dev/null || true
    if ip -o addr show dev "$dut" | grep -w "$DUT_IP" >/dev/null; then
        ip addr del "$DUT_IP/$PREFIX" dev "$dut" || status=1
    fi
    if ip netns list | grep -w "$NETNS" >/dev/null; then
        # Deleting the namespace destroys the macvlan child with it.
        ip netns del "$NETNS" || status=1
    fi
    sleep 0.5
    ip netns list | grep -w "$NETNS" >/dev/null && { echo "namespace $NETNS remains" >&2; status=1; }
    ip -o addr show | grep -w "$DUT_IP" >/dev/null && { echo "$DUT_IP remains" >&2; status=1; }
    ip -o link show | grep -w "$CHILD" >/dev/null && { echo "$CHILD remains" >&2; status=1; }
    ip -o route show | grep "^10\.77\.0\." >/dev/null && { echo "10.77.0.0 route remains" >&2; status=1; }
    ip route show >"$state/routes-after-restore.txt"
    if [[ -r $state/tcp-queue.json ]]; then
        # Idempotent; reads back channels, rule, n-tuple feature, RSS table and IRQ affinity.
        "${tcp_queue[@]}" restore --state "$state" || status=1
    fi
    if [[ -r $state/routes-before.txt ]] && ! diff -q "$state/routes-before.txt" "$state/routes-after-restore.txt" >/dev/null; then
        echo "routing table differs from the pre-setup snapshot" >&2; status=1
    fi
    if ((status == 0)); then
        mv "$state/coexist-net.json" "$state/coexist-net.restored.json"
        echo "coexistence path removed; routing table identical to snapshot"
    fi
    exit "$status"
    ;;
verify)
    [[ -r $state/coexist-net.json ]] || { echo "no coexistence state in $state" >&2; exit 1; }
    ip netns list | grep -w "$NETNS" >/dev/null || { echo "namespace $NETNS absent" >&2; exit 1; }
    ip -o addr show | grep -w "$DUT_IP" >/dev/null || { echo "$DUT_IP absent" >&2; exit 1; }
    if [[ -r $state/tcp-queue.json ]]; then
        "${tcp_queue[@]}" verify --state "$state" || exit 1
    fi
    echo "coexistence path present"
    ;;
*)
    echo "usage: $0 setup --pair dpdk|af_xdp --state DIR [--tcp-queue CPU] | restore --state DIR | verify --state DIR" >&2
    exit 64 ;;
esac
