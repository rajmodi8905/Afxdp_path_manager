#!/usr/bin/env bash
set -euo pipefail

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../../.." && pwd)
common_dir="$repo_dir/bench/common"
probe="$repo_dir/bench/baselines/xdp_redirect/probe.py"
native_audit="$repo_dir/bench/manager/native_only/audit.py"
efficiency_collect="$repo_dir/bench/efficiency/collect.py"
efficiency_summarize="$repo_dir/bench/efficiency/summarize.py"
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
(( packet_count == duration * rate_pps )) || {
    echo "count must equal duration * rate-pps" >&2
    exit 64
}

output=${output:-"$repo_dir/bench/results/b4-kni-nic-$(date -u +%Y%m%dT%H%M%SZ)"}
output=$(realpath -m "$output")
state_dir="$output/raw/state"
kni_interface=amma_kni0
module="$repo_dir/bench/.build/kni_bridge/source/kernel/linux/kni/rte_kni.ko"
manifest="$repo_dir/bench/.build/kni_bridge/build-manifest.json"
app="$script_dir/build/kni_nic"
reflector="$script_dir/reflector_loader"
reflector_object="$script_dir/kni_reflector_kern.o"
manager=${BENCH_MANAGER_BINARY:-"$repo_dir/onvm/onvm_mgr/build/onvm_mgr_combined"}
bpf_object=${BENCH_BPF_OBJECT:-"$repo_dir/onvm/onvm_mgr/afxdp/af_xdp_kern.o"}
bench_validate_state_dir "$state_dir"
mkdir -p "$state_dir" "$output/raw" "$output/probe"

for artifact in "$module" "$manifest" "$app" "$reflector" \
                "$reflector_object" "$manager" "$bpf_object"; do
    [[ -r $artifact ]] || {
        echo "missing Stage 14 artifact: $artifact; build as repository user" >&2
        exit 66
    }
done
for executable in "$app" "$reflector" "$manager"; do
    [[ -x $executable ]] || { echo "not executable: $executable" >&2; exit 66; }
done
grep -Fqx 'AFXDP_BUILD_MODE=release' < <(strings "$manager") || {
    echo "KNI physical baseline refuses a validation manager build" >&2
    exit 1
}
[[ ! -d /sys/module/rte_kni ]] || { echo "refusing pre-existing rte_kni" >&2; exit 1; }
[[ ! -e /sys/class/net/$kni_interface ]] || { echo "refusing pre-existing KNI netdev" >&2; exit 1; }
[[ ! -e /sys/class/net/$DUT_AF_XDP/master ]] || {
    echo "refusing DUT Port 0 already enslaved to a master" >&2
    exit 1
}
default_iface=$(ip route show default | awk '{for(i=1;i<=NF;i++) if($i=="dev"){print $(i+1); exit}}')
case $default_iface in
    "$DUT_AF_XDP"|"$DUT_DPDK"|"$GEN_AF_XDP"|"$GEN_DPDK")
        echo "refusing benchmark interface used by default route: $default_iface" >&2
        exit 1
        ;;
esac
if ip -o addr show dev "$DUT_AF_XDP" scope global | grep -q .; then
    echo "refusing DUT Port 0 with a global address: $DUT_AF_XDP" >&2
    exit 1
fi

app_pid=
manager_pid=
reflector_pid=
perf_pid=
efficiency_pid=
cleanup() {
    local status=$?
    trap - EXIT INT TERM
    set +e
    "$script_dir/cleanup.sh" "$state_dir" || status=1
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
generator_mtu=$(<"/sys/class/net/$GEN_AF_XDP/mtu")
printf '%s\n' "$generator_mtu" >"$state_dir/gen-afxdp-mtu.before"
if (( generator_mtu > 3498 )); then
    ip link set dev "$GEN_AF_XDP" mtu 1500
fi

BENCHMARK=b4-kni-nic VARIANT=kni_physical_recirculation \
BENCH_GENERATOR=raw-af-packet-cross-port-recirculation-probe \
BENCH_CHAIN_LENGTH=4 BENCH_DURATION_SECONDS="$duration" \
BENCH_POLLING_MODE=busy-wait python3 "$common_dir/metadata.py" \
    --output "$output/metadata.json" --benchmark b4-kni-nic \
    --variant kni_physical_recirculation --frame-size "$frame_size" --run 1
cp "$manifest" "$output/raw/kni-build-manifest.json"
"$common_dir/counters.sh" --output "$output/raw/nic-before.json" \
    --interfaces "$DUT_AF_XDP" "$DUT_DPDK" "$GEN_AF_XDP" "$GEN_DPDK"
ip route show default >"$output/raw/default-route-before.txt"

insmod "$module" carrier=on
touch "$state_dir/rte_kni.owned"
[[ -c /dev/kni ]] || { echo "/dev/kni was not created" >&2; exit 1; }

"$reflector" --interface "$GEN_AF_XDP" --object "$reflector_object" \
    --stats "$output/raw/reflector-stats.json" \
    --duration "$((duration + 30 + BENCH_RUNTIME_EXTRA))" >"$output/raw/reflector.log" 2>&1 &
reflector_pid=$!
if ! bench_register_pid "$state_dir" "$reflector_pid" kni-physical-reflector; then
    wait "$reflector_pid" 2>/dev/null || true
    cat "$output/raw/reflector.log" >&2
    echo "reflector exited during ownership registration" >&2
    exit 1
fi
for _ in {1..100}; do
    kill -0 "$reflector_pid" 2>/dev/null || break
    grep -Fq 'REFLECTOR_READY ' "$output/raw/reflector.log" && break
    sleep 0.1
done
grep -Fq 'REFLECTOR_READY ' "$output/raw/reflector.log" || {
    cat "$output/raw/reflector.log" >&2
    echo "reflector readiness failed" >&2
    exit 1
}
"$common_dir/xdp.sh" mark-owned "$state_dir" "$GEN_AF_XDP"

manager_prefix="stage14_native_$(basename "$output" | tr -c '[:alnum:]' '_')"
ulimit -l unlimited
env AFXDP_HUGE_DIR="$state_dir/hugetlbfs" \
    AFXDP_FILE_PREFIX="$manager_prefix" AFXDP_CROSSCHAIN_MODE=off \
    AFXDP_MANAGER_CORE=28 AFXDP_NATIVE_NF_CORES=26,27 \
    stdbuf -oL -eL "$manager" -l 24-28 -n 4 --master-lcore 28 \
    --no-pci --huge-dir="$state_dir/hugetlbfs" \
    --file-prefix="$manager_prefix" -- \
    -d "$DUT_AF_XDP" -Q 0 -N -z -f "$bpf_object" \
    -C simple_forward,simple_forward --bench-native-only -v \
    -t "$((duration + 30 + BENCH_RUNTIME_EXTRA))" >"$output/raw/manager.log" 2>&1 &
manager_pid=$!
manager_audit_pid=$manager_pid
printf '%s\n' "$manager_pid" >"$output/raw/manager.pid"
bench_register_pid "$state_dir" "$manager_pid" kni-physical-native-manager
for _ in {1..200}; do
    kill -0 "$manager_pid" 2>/dev/null || break
    grep -Fq '"native_only_audit":true' "$output/raw/manager.log" && break
    sleep 0.1
done
grep -Fq '"native_only_audit":true' "$output/raw/manager.log" || {
    cat "$output/raw/manager.log" >&2
    echo "two-NF native manager readiness failed" >&2
    exit 1
}
"$common_dir/xdp.sh" mark-owned "$state_dir" "$DUT_AF_XDP"

app_prefix="stage14_kni_$(basename "$output" | tr -c '[:alnum:]' '_')"
dut_port0_mac=$(<"/sys/class/net/$DUT_AF_XDP/address")
stdbuf -oL -eL "$app" -l 30 -n 4 -w "$DUT_DPDK_PCI" \
    --huge-dir="$state_dir/hugetlbfs" --file-prefix="$app_prefix" -- \
    --duration "$((duration + 30 + BENCH_RUNTIME_EXTRA))" --stats "$output/raw/dpdk-kni-stats.json" \
    --egress-source-mac "$dut_port0_mac" \
    >"$output/raw/dpdk-kni.log" 2>&1 &
app_pid=$!
bench_register_pid "$state_dir" "$app_pid" kni-physical-dpdk
for _ in {1..200}; do
    kill -0 "$app_pid" 2>/dev/null || break
    if grep -Fq '"kni_nic_ready":true' "$output/raw/dpdk-kni.log" &&
       [[ -e /sys/class/net/$kni_interface ]]; then
        break
    fi
    sleep 0.1
done
if ! grep -Fq '"kni_nic_ready":true' "$output/raw/dpdk-kni.log"; then
    cat "$output/raw/dpdk-kni.log" >&2
    echo "DPDK/KNI readiness failed" >&2
    exit 1
fi

if command -v nmcli >/dev/null && systemctl is-active --quiet NetworkManager; then
    nmcli device set "$kni_interface" managed no
    unmanaged=0
    for _ in {1..50}; do
        if [[ $(nmcli -g GENERAL.NM-MANAGED device show "$kni_interface" 2>/dev/null) == no ]]; then
            unmanaged=1
            break
        fi
        sleep 0.1
    done
    (( unmanaged == 1 )) || {
        echo "NetworkManager did not release the owned KNI netdev" >&2
        exit 1
    }
    sleep 1
    nmcli -f GENERAL device show "$kni_interface" \
        >"$output/raw/kni-network-manager.txt"
fi
ip link set dev "$kni_interface" up
ip -j link show dev "$kni_interface" >"$output/raw/kni-link-ready.json"
grep -Fq '"UP"' "$output/raw/kni-link-ready.json" || {
    echo "KNI netdev did not remain UP before tc attachment" >&2
    exit 1
}
tc qdisc add dev "$kni_interface" clsact
touch "$state_dir/kni-clsact.owned"
tc filter add dev "$kni_interface" ingress protocol 0x88b5 \
    flower skip_hw action mirred egress redirect dev "$DUT_AF_XDP"
tc -j qdisc show dev "$kni_interface" >"$output/raw/kni-qdisc.json"
tc -j -s filter show dev "$kni_interface" ingress \
    >"$output/raw/kni-filter-before.json"
printf '{"interface":"%s","egress":"%s","mechanism":"tc-clsact-mirred","ether_type":"0x88b5"}\n' \
    "$kni_interface" "$DUT_AF_XDP" >"$output/raw/kernel-path.json"
ip -details link show dev "$DUT_AF_XDP" >"$output/raw/dut-port0-link.txt"

capture_kni_counters() {
    local destination=$1 base="/sys/class/net/$kni_interface/statistics"
    printf '{"rx_packets":%s,"rx_bytes":%s,"rx_dropped":%s}\n' \
        "$(<"$base/rx_packets")" "$(<"$base/rx_bytes")" \
        "$(<"$base/rx_dropped")" >"$destination"
}
capture_kni_counters "$output/raw/kni-before.json"
printf '{"name":"rte_kni","loaded":true,"refcount":%s}\n' \
    "$(awk '$1=="rte_kni"{print $3}' /proc/modules)" \
    >"$output/raw/module-state.json"
ps -e -o pid=,ppid=,comm=,args= >"$output/raw/processes-ready.txt"
ip -j link show dev "$kni_interface" >"$output/raw/kni-link-pretraffic.json"
grep -Fq '"UP"' "$output/raw/kni-link-pretraffic.json" || {
    echo "KNI netdev transitioned down before traffic" >&2
    exit 1
}

if [[ ${BENCH_POINT_MODE:-0} == 1 ]]; then
    bench_measure_paper_point --retire-reflector "$reflector_pid" \
        --stop-pid "$manager_pid" --stop-pid "$app_pid"
    exit 0
fi

"$common_dir/perf.sh" --output "$output/raw/perf.csv" --duration "$duration" &
perf_pid=$!
bench_register_pid "$state_dir" "$perf_pid" perf-stat
python3 "$efficiency_collect" --output "$output/raw/efficiency-attribution.json" \
    --duration "$duration" --cpu-set "$DUT_BENCH_CPUS" \
    --user-component "manager-control:$manager_pid:28" \
    --user-component "native-rx:$manager_pid:24" \
    --user-component "native-tx:$manager_pid:25" \
    --user-component "af-xdp-nf1:$manager_pid:26" \
    --user-component "af-xdp-nf2:$manager_pid:27" \
    --user-component "dpdk-nf-kni:$app_pid:30" \
    --kernel-component "kni-kernel-networking:$DUT_BENCH_CPUS" &
efficiency_pid=$!
bench_register_pid "$state_dir" "$efficiency_pid" efficiency-attribution
ingress_mac=$(<"/sys/class/net/$DUT_DPDK/address")
generator_port0_mac=$(<"/sys/class/net/$GEN_AF_XDP/address")
probe_status=0
taskset -c "$BENCH_PROBE_CPU" python3 "$probe" --interface "$GEN_DPDK" \
    --receive-interface "$GEN_AF_XDP" --source-mac "$generator_port0_mac" \
    --peer-mac "$ingress_mac" --expected-source-mac "$dut_port0_mac" \
    --output "$output/probe" \
    --count "$packet_count" --rate-pps "$rate_pps" --frame-size "$frame_size" \
    --send-path-id 10 --path-id 11 --expected-hops 4 --timeout 5 \
    >"$output/raw/probe.log" || probe_status=$?
# The manager emits machine-readable socket health every two seconds.  Keep it
# alive for one complete interval after the last packet so even a one-second
# correctness run has a post-traffic record for the fail-closed audit.
sleep 3
ip -j -s -d link show dev "$kni_interface" >"$output/raw/kni-link-after.json"
ip -j -s -d link show dev "$DUT_AF_XDP" >"$output/raw/dut-port0-after.json"
tc -j -s filter show dev "$kni_interface" ingress \
    >"$output/raw/kni-filter-after.json"
wait "$perf_pid"
perf_pid=
wait "$efficiency_pid"
efficiency_pid=
capture_kni_counters "$output/raw/kni-after.json"
"$common_dir/counters.sh" --output "$output/raw/nic-after.json" \
    --interfaces "$DUT_AF_XDP" "$DUT_DPDK" "$GEN_AF_XDP" "$GEN_DPDK"
ip route show default >"$output/raw/default-route-after.txt"
ps -e -o pid=,ppid=,comm=,args= >"$output/raw/processes-after-traffic.txt"

kill -INT "$manager_pid" "$reflector_pid"
wait "$manager_pid"
manager_pid=
wait "$reflector_pid"
reflector_pid=
tc qdisc del dev "$kni_interface" clsact
kill -INT "$app_pid"
wait "$app_pid"
app_pid=

python3 "$native_audit" --log "$output/raw/manager.log" \
    --validation "$output/probe/validation.json" --manager-pid "$manager_audit_pid" \
    --process-snapshot "$output/raw/processes-ready.txt" \
    --process-snapshot "$output/raw/processes-after-traffic.txt" \
    --expected-native-nfs 2 --output "$output/native-summary.json"

"$common_dir/latency.sh" "$output/probe/latency-us.txt" \
    "$output/raw/latency.json"
received=$(python3 - "$output/probe/validation.json" <<'PY_VALIDATION'
import json
import pathlib
import sys
value = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
if not value.get("passed"):
    raise SystemExit("final sequence/path/hop validation failed")
print(value["valid_packets"])
PY_VALIDATION
)
python3 "$efficiency_summarize" --perf "$output/raw/perf.csv" \
    --attribution "$output/raw/efficiency-attribution.json" \
    --packets "$received" --duration "$duration" \
    --output "$output/efficiency-summary.json"
python3 "$common_dir/result_writer.py" --metadata "$output/metadata.json" \
    --perf "$output/raw/perf.csv" \
    --counters-before "$output/raw/nic-before.json" \
    --counters-after "$output/raw/nic-after.json" \
    --rx-interface "$DUT_DPDK" --duration "$duration" \
    --offered-packets "$packet_count" --received-packets "$received" \
    --latency "$output/raw/latency.json" \
    --validation "$output/probe/validation.json" \
    --output "$output/b4-kni-nic.csv"

python3 "$script_dir/audit.py" \
    --validation "$output/probe/validation.json" \
    --dpdk "$output/raw/dpdk-kni-stats.json" \
    --reflector "$output/raw/reflector-stats.json" \
    --native "$output/native-summary.json" \
    --kni-before "$output/raw/kni-before.json" \
    --kni-after "$output/raw/kni-after.json" \
    --kernel-path "$output/raw/kernel-path.json" \
    --kernel-filter "$output/raw/kni-filter-after.json" \
    --manifest "$output/raw/kni-build-manifest.json" \
    --route-before "$output/raw/default-route-before.txt" \
    --route-after "$output/raw/default-route-after.txt" \
    --dut-afxdp "$DUT_AF_XDP" --output "$output/kni-nic-summary.json"

"$common_dir/xdp.sh" assert-clean "$state_dir"
echo "Stage 14 KNI physical recirculation PASS: $output"
