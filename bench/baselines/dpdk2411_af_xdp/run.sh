#!/usr/bin/env bash
# P6 reference: DPDK 24.11 LTS testpmd (macswap, one port, one queue) over the
# net_af_xdp PMD on DUT_AF_XDP. Build with setup.sh as the repository user.
# Same launcher contract as the other baselines (point mode -> measure_point).
set -euo pipefail

baseline_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$baseline_dir/../../.." && pwd)
common_dir="$repo_dir/bench/common"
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
        -h|--help) echo "usage: $0 --output DIR [--duration S] [--frame-size N] [--rate-pps N] [--count N]"; exit 0 ;;
        *) echo "unknown option: $1" >&2; exit 64 ;;
    esac
done
[[ $duration =~ ^[0-9]+$ && $duration -gt 0 ]] || exit 64
[[ $frame_size =~ ^[0-9]+$ && $frame_size -ge 64 && $frame_size -le 1518 ]] || exit 64
[[ $rate_pps =~ ^[0-9]+$ && $rate_pps -gt 0 ]] || exit 64
[[ ${BENCH_POINT_MODE:-0} == 1 ]] || { echo "only point mode (run_point.py) is supported" >&2; exit 64; }

# Built by setup.sh under the invoking user's home (never by this root script).
prefix=${DPDK2411_PREFIX:-"/home/${SUDO_USER:-$USER}/xpm-next/p6-references/dpdk-24.11"}
manifest="$prefix/build-manifest.json"
testpmd="$prefix/install/bin/dpdk-testpmd"
[[ -x $testpmd && -f $manifest ]] || { echo "missing DPDK 24.11 build; run setup.sh as the user" >&2; exit 1; }
libdir=$(dirname "$(python3 -I -c 'import json,sys;print(json.load(open(sys.argv[1]))["paths"]["pmd"])' "$manifest")")
python3 -I - "$manifest" "$testpmd" <<'PY'
import hashlib, json, sys
manifest, binary = sys.argv[1:]
expected = json.load(open(manifest))['binaries']['dpdk-testpmd']
if hashlib.sha256(open(binary, 'rb').read()).hexdigest() != expected:
    raise SystemExit('dpdk-testpmd differs from its build manifest')
PY

fwd_core=${DPDK2411_FWD_CORE:-28}
main_core=${DPDK2411_MAIN_CORE:-24}
busy_budget=${DPDK2411_BUSY_BUDGET:-64}   # PMD default (ETH_AF_XDP_DFLT_BUSY_BUDGET)
ring=${DPDK2411_RING:-2048}               # PMD default (XSK_RING_CONS__DEFAULT_NUM_DESCS)

output=$(realpath -m "${output:?--output is required}")
state_dir="$output/raw/state"
bench_validate_state_dir "$state_dir"
mkdir -p "$state_dir" "$output/raw"

management_iface=$(ip -o route show default | awk 'NR==1 {for(i=1;i<=NF;i++) if($i=="dev") print $(i+1)}')
[[ -n $management_iface && $DUT_AF_XDP != "$management_iface" ]] || { echo "refusing the management interface" >&2; exit 1; }

app_pid=
cleanup() {
    local status=$?
    trap - EXIT INT TERM
    set +e
    if [[ -n ${app_pid:-} ]] && kill -0 "$app_pid" 2>/dev/null; then
        kill -INT "$app_pid"
        for _ in {1..50}; do kill -0 "$app_pid" 2>/dev/null || break; sleep 0.1; done
        kill -0 "$app_pid" 2>/dev/null && kill -TERM "$app_pid"
        wait "$app_pid" 2>/dev/null
    fi
    "$common_dir/cleanup.sh" "$state_dir" || status=1
    if [[ -n ${SUDO_UID:-} ]]; then chown -R "$SUDO_UID:${SUDO_GID:-$SUDO_UID}" "$output" 2>/dev/null; fi
    exit "$status"
}
trap cleanup EXIT INT TERM

"$common_dir/xdp.sh" snapshot "$state_dir"
"$common_dir/nic.sh" snapshot "$state_dir"
"$common_dir/cpu.sh" snapshot "$state_dir"
"$common_dir/hugepages.sh" snapshot "$state_dir"
"$common_dir/cpu.sh" prepare "$state_dir"
"$common_dir/hugepages.sh" prepare "$state_dir"
if (($(bench_current_channels "$DUT_AF_XDP") != 1)); then ethtool -L "$DUT_AF_XDP" combined 1; fi

BENCHMARK=b1-dpdk2411-af-xdp VARIANT=dpdk2411_af_xdp_testpmd BENCH_GENERATOR=capacitygen \
BENCH_DURATION_SECONDS="$duration" python3 "$common_dir/metadata.py" \
    --output "$output/metadata.json" --benchmark b1-dpdk2411-af-xdp \
    --variant dpdk2411_af_xdp_testpmd --frame-size "$frame_size" --run 1
cp "$manifest" "$output/raw/build-manifest.json"
python3 -I - "$output/raw/reference-config.json" "$DUT_AF_XDP" "$fwd_core" "$main_core" \
    "$busy_budget" "$ring" <<'PY'
import json, pathlib, sys
out, iface, fwd, main, budget, ring = sys.argv[1:]
read = lambda p: pathlib.Path(p).read_text().strip() if pathlib.Path(p).exists() else None
json.dump({
    'schema_version': 1, 'classification': 'DPDK-24.11-net_af_xdp-testpmd',
    'port': 'DUT_AF_XDP', 'interface': iface, 'queues': 1, 'forward_mode': 'macswap',
    'forwarding_lcore': int(fwd), 'main_lcore': int(main), 'busy_budget': int(budget),
    'rx_tx_descriptors': int(ring), 'per_packet_work': 'MAC swap only (no hop counter)',
    'napi_defer_hard_irqs': read(f'/sys/class/net/{iface}/napi_defer_hard_irqs'),
    'gro_flush_timeout': read(f'/sys/class/net/{iface}/gro_flush_timeout'),
    'note': 'busy polling is only effective with non-zero napi_defer_hard_irqs/gro_flush_timeout, '
            'which this launcher deliberately leaves unchanged (readback above).',
}, open(out, 'w'), indent=2, sort_keys=True)
PY

file_prefix="p6_dpdk2411_$(basename "$output" | tr -c '[:alnum:]' '_')"
ulimit -l unlimited
env LD_LIBRARY_PATH="$libdir:$(dirname "$libdir")" stdbuf -oL -eL "$testpmd" \
    -l "$main_core,$fwd_core" --main-lcore "$main_core" -n 4 --no-pci \
    -d "$libdir" --file-prefix "$file_prefix" --huge-dir "$state_dir/hugetlbfs" \
    --vdev "net_af_xdp0,iface=$DUT_AF_XDP,start_queue=0,queue_count=1,busy_budget=$busy_budget" -- \
    --nb-cores=1 --rxq=1 --txq=1 --rxd="$ring" --txd="$ring" --forward-mode=macswap \
    --stats-period 1 --auto-start >"$output/raw/app.log" 2>&1 &
app_pid=$!
bench_register_pid "$state_dir" "$app_pid" dpdk2411-testpmd

for _ in {1..300}; do
    if ! kill -0 "$app_pid" 2>/dev/null; then
        wait "$app_pid" || true; cat "$output/raw/app.log" >&2
        echo "testpmd exited before readiness" >&2; exit 1
    fi
    grep -Fq 'Start automatic packet forwarding' "$output/raw/app.log" && break
    sleep 0.1
done
grep -Fq 'Start automatic packet forwarding' "$output/raw/app.log" || { echo "testpmd readiness timeout" >&2; exit 1; }
"$common_dir/xdp.sh" mark-owned "$state_dir" "$DUT_AF_XDP"
ps -e -o pid=,ppid=,comm=,args= >"$output/raw/processes-ready.txt"
bench_measure_paper_point --stop-pid "$app_pid"
