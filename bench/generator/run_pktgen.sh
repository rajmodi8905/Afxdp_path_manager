#!/usr/bin/env bash
set -euo pipefail

generator_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$generator_dir/../.." && pwd)
# shellcheck source=../common/lib.sh
source "$repo_dir/bench/common/lib.sh"
bench_load_config "$repo_dir"

profile=throughput
ports=dual
output=
frame_size=${FRAME_SIZE:-64}
rate=${RATE_PERCENT:-10}
duration=${DURATION_SECONDS:-10}
target=${GENERATOR_RTE_TARGET:-x86_64-generator-linuxapp-gcc}

while (($#)); do
    case $1 in
        --profile) profile=${2:?}; shift 2 ;;
        --ports) ports=${2:?}; shift 2 ;;
        --output) output=${2:?}; shift 2 ;;
        --frame-size) frame_size=${2:?}; shift 2 ;;
        --rate) rate=${2:?}; shift 2 ;;
        --duration) duration=${2:?}; shift 2 ;;
        -h|--help)
            echo "usage: $0 [--profile throughput|latency|dual-port] [--ports afxdp|dpdk|dual] [--output DIR] [--frame-size N] [--rate PCT] [--duration SEC]"
            exit 0
            ;;
        *) echo "unknown option: $1" >&2; exit 64 ;;
    esac
done

[[ $profile == throughput || $profile == latency || $profile == dual-port ]] || exit 64
[[ $ports == afxdp || $ports == dpdk || $ports == dual ]] || exit 64
[[ $frame_size =~ ^[0-9]+$ && $frame_size -ge 64 && $frame_size -le 1518 ]] || exit 64
[[ $rate =~ ^[0-9]+([.][0-9]+)?$ ]] || exit 64
[[ $duration =~ ^[0-9]+$ && $duration -gt 0 ]] || exit 64
bench_require_root

binary="$repo_dir/tools/Pktgen/pktgen-dpdk/app/$target/pktgen"
[[ -x $binary ]] || { echo "missing generator binary; run build_pktgen.sh" >&2; exit 66; }
output=${output:-"$repo_dir/bench/results/generator-$(date -u +%Y%m%dT%H%M%SZ)"}
mkdir -p "$output"

case $profile in
    throughput) lua="$generator_dir/pktgen/throughput.lua" ;;
    latency) lua="$generator_dir/pktgen/latency.lua" ;;
    dual-port) lua="$generator_dir/pktgen/dual_port.lua" ;;
esac

eal_devices=()
mapping=
port_list=
case $ports in
    afxdp)
        eal_devices=(-w "$GEN_AF_XDP_PCI")
        mapping='[17:18].0'
        port_list=0
        ;;
    dpdk)
        eal_devices=(-w "$GEN_DPDK_PCI")
        mapping='[17:18].0'
        port_list=0
        ;;
    dual)
        eal_devices=(-w "$GEN_AF_XDP_PCI" -w "$GEN_DPDK_PCI")
        mapping='[17:18].0,[19:20].1'
        port_list=0-1
        ;;
esac

run_id=$(basename "$output")
file_prefix="amma_pktgen_${run_id//[^[:alnum:]]/_}"
export FRAME_SIZE="$frame_size" RATE_PERCENT="$rate"
export DURATION_MS=$((duration * 1000)) PKTGEN_PORTS="$port_list"
export PKTGEN_OUTPUT="$output/generator-stats.jsonl"
export GENERATOR_TYPE=dpdk-pktgen

python3 - "$output/generator.json" "$profile" "$ports" "$frame_size" "$rate" "$duration" <<'PY'
import json
import pathlib
import sys

path, profile, ports, size, rate, duration = sys.argv[1:]
pathlib.Path(path).write_text(json.dumps({
    "generator": "dpdk-pktgen", "profile": profile, "ports": ports,
    "frame_size": int(size), "rate_percent": float(rate),
    "duration_seconds": int(duration),
}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
PY

ulimit -l unlimited
exec "$binary" -l "$GEN_BENCH_CPUS" -n 4 "${eal_devices[@]}" \
    --file-prefix "$file_prefix" -- --promiscuous -m "$mapping" \
    -f "$lua" 2>&1 | tee "$output/pktgen.log"
