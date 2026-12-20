#!/usr/bin/env bash
# A bounded hardware qualification; never a final capacity claim.
set -euo pipefail
script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../../.." && pwd)
common_dir="$repo_dir/bench/common"
source "$common_dir/lib.sh"
bench_load_config "$repo_dir"
bench_require_root
output=${1:?provide an unused benchmark result directory}
output=$(realpath -m "$output")
state_dir="$output/raw/state"
bench_validate_state_dir "$state_dir"
[[ ! -e $output ]] || { echo "refusing existing calibration output" >&2; exit 64; }
mkdir -p "$state_dir" "$output/generator"
binary="$script_dir/build/bench_pointgen"
loader="$repo_dir/bench/baselines/xdp_tx/loader"
object="$repo_dir/bench/baselines/xdp_tx/xdp_tx_kern.o"
[[ -x $binary && -x $loader && -r $object ]] || {
    echo "build pointgen and XDP_TX as the repository user first" >&2; exit 66;
}
cleanup() {
    local status=$?
    trap - EXIT INT TERM
    set +e
    "$common_dir/cleanup.sh" "$state_dir" || status=1
    if [[ -n ${SUDO_UID:-} ]]; then
        chown -R "$SUDO_UID:${SUDO_GID:-$SUDO_UID}" "$output"
    fi
    exit "$status"
}
trap cleanup EXIT INT TERM
"$common_dir/xdp.sh" snapshot "$state_dir"
"$common_dir/nic.sh" snapshot "$state_dir"
"$common_dir/cpu.sh" snapshot "$state_dir"
"$common_dir/hugepages.sh" snapshot "$state_dir"
"$common_dir/cpu.sh" prepare "$state_dir"
"$common_dir/nic.sh" prepare "$state_dir"
"$common_dir/hugepages.sh" prepare "$state_dir"
gen_hp="/sys/devices/system/node/node$GEN_NUMA/hugepages/hugepages-2048kB/nr_hugepages"
if (( $(<"$gen_hp") < 256 )); then printf '256\n' >"$gen_hp"; fi
[[ $(cat "${gen_hp%/*}/free_hugepages") -ge 256 ]] || {
    echo "insufficient generator-local hugepages" >&2; exit 69;
}
"$loader" --interface "$DUT_AF_XDP" --object "$object" \
    --stats "$output/raw/xdp-stats.json" --duration 40 >"$output/raw/xdp.log" 2>&1 &
loader_pid=$!
bench_register_pid "$state_dir" "$loader_pid" pointgen-calibration-xdp
"$common_dir/xdp.sh" mark-owned "$state_dir" "$DUT_AF_XDP"
for _ in {1..100}; do
    kill -0 "$loader_pid" 2>/dev/null || { cat "$output/raw/xdp.log" >&2; exit 1; }
    if ip -details link show dev "$DUT_AF_XDP" | grep -Eq 'prog/xdp|xdp id'; then break; fi
    sleep 0.05
done
peer_mac=$(<"/sys/class/net/$DUT_AF_XDP/address")
source_mac=$(<"/sys/class/net/$GEN_AF_XDP/address")
prefix="pgcal_$(basename "$output" | tr -c '[:alnum:]' '_')"
ulimit -l unlimited
"$binary" -l 16-18 -n 4 --master-lcore 16 -w "$GEN_AF_XDP_PCI" \
    --socket-mem=0,0,512,0 --huge-dir="$state_dir/hugetlbfs" --file-prefix="$prefix" -- \
    --tx-device "$GEN_AF_XDP_PCI" --rx-device "$GEN_AF_XDP_PCI" \
    --source "$source_mac" --destination "$peer_mac" --final-source "$peer_mac" \
    --duration 5 --warmup 1 --rate-pps 1000 --frame-size 64 --path 1 --hops 0 \
    --output "$output/generator" >"$output/raw/generator.log" 2>&1 &
generator_pid=$!
bench_register_pid "$state_dir" "$generator_pid" pointgen-calibration-generator
for _ in {1..600}; do
    kill -0 "$generator_pid" 2>/dev/null || {
        cat "$output/raw/generator.log" >&2; exit 1;
    }
    [[ ! -e $output/generator/ready ]] || break
    sleep 0.05
done
[[ -e $output/generator/ready ]] || { echo "generator readiness timeout" >&2; exit 1; }
: >"$output/generator/start"
wait "$generator_pid"
kill -INT "$loader_pid"
wait "$loader_pid"
python3 - "$output" <<'PY'
import json
from pathlib import Path
import sys
root=Path(sys.argv[1])
result=json.loads((root/'generator/result.json').read_text())
errors=[]
for field in ('duplicates','out_of_order_packets','malformed_packets','wrong_path_id',
              'wrong_hop_count','wrong_mac','bad_timestamps','recirculation_tx_drops',
              'generator_rx_missed','generator_rx_nombuf','generator_rx_errors',
              'generator_tx_errors','tx_allocation_failures','sample_overflow'):
    if result[field] != 0: errors.append(field)
if result['offered_packets'] <= 0 or result['offered_packets'] != result['received_packets']:
    errors.append('measured packet count mismatch')
if result['warmup_offered_packets'] != result['warmup_received_packets']:
    errors.append('warmup packet count mismatch')
actual=result['offered_packets']/result['duration_seconds']
if abs(actual-result['target_offered_pps'])/result['target_offered_pps'] > 0.01:
    errors.append('generator rate mismatch')
if result['latency_samples'] != result['received_packets']:
    errors.append('latency sample count mismatch')
audit={'passed':not errors,'capacity_claim':False,'errors':errors,'generator_result':result}
(root/'calibration-summary.json').write_text(json.dumps(audit,indent=2)+'\n')
print(json.dumps(audit,sort_keys=True))
if errors: raise SystemExit(1)
PY
"$common_dir/xdp.sh" assert-clean "$state_dir"
