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
run_id=${RUN_ID:-$(date -u +%Y%m%dT%H%M%SZ)}
run_dir="$repo_dir/logs/stage-9/$run_id-chain-scaling"
mkdir -p "$run_dir"
exec > >(tee -a "$run_dir/chain-scaling.log") 2>&1

mapfile -t local_cpus < <(lscpu -p=CPU,NODE | awk -F, -v n="$AFXDP_NUMA_NODE" '$1!~/^#/ && $2==n {print $1}')
mapfile -t remote0_cpus < <(lscpu -p=CPU,NODE | awk -F, -v n=0 '$1!~/^#/ && $2==n {print $1}')
mapfile -t remote1_cpus < <(lscpu -p=CPU,NODE | awk -F, -v n=1 '$1!~/^#/ && $2==n {print $1}')
(( ${#local_cpus[@]} >= 8 && ${#remote0_cpus[@]} >= 4 && ${#remote1_cpus[@]} >= 2 )) || {
    echo "need 8 DUT-local, 4 node-0, and 2 node-1 CPUs for a non-overlapping 4+4 NF plan" >&2
    exit 1
}

export AFXDP_NATIVE_NF_CORES="${local_cpus[2]},${local_cpus[3]},${remote0_cpus[2]},${remote0_cpus[3]}"
export AFXDP_ONVM_NF_CORES="${local_cpus[6]},${local_cpus[7]},${remote1_cpus[0]},${remote1_cpus[1]}"
export AFXDP_MANAGER_CORE=${remote0_cpus[1]}
export AFXDP_EAL_MASTER_CORE=${local_cpus[0]}
eal_master_core=$AFXDP_EAL_MASTER_CORE
AFXDP_CORE_LIST="${remote0_cpus[0]},${remote0_cpus[1]},${remote0_cpus[2]},${remote0_cpus[3]},${remote1_cpus[0]},${remote1_cpus[1]}"
for cpu in "${local_cpus[@]}"; do AFXDP_CORE_LIST+=",$cpu"; done
export AFXDP_CORE_LIST

{
    echo "run_id=$run_id"
    echo "dut_numa_node=$AFXDP_NUMA_NODE"
    echo "generator_numa_node=$AFXDP_GENERATOR_NUMA_NODE"
    echo "eal_cores=$AFXDP_CORE_LIST"
    echo "eal_master_core=$eal_master_core"
    echo "manager_core=$AFXDP_MANAGER_CORE"
    echo "native_nf_cores=$AFXDP_NATIVE_NF_CORES"
    echo "onvm_nf_cores=$AFXDP_ONVM_NF_CORES"
    for node in /sys/devices/system/node/node*/distance; do
        printf '%s=' "$(basename "$(dirname "$node")")"
        tr -d '\n' <"$node"
        printf '\n'
    done
} >"$run_dir/core-plan.txt"
cat "$run_dir/core-plan.txt"

csv="$run_dir/chain-scaling-results.csv"
echo 'chain_length,wire_size,p0_offered_mpps,p0_tx_mpps,p0_tx_gbps,p0_nf_min_rx,p0_nf_max_rx,p0_nf_drops,p1_offered_mpps,p1_tx_mpps,p1_tx_gbps,p1_nf_min_rx,p1_nf_max_rx,p1_nf_drops,evidence' >"$csv"

for chain_length in 2 3 4; do
    native_chain=simple_forward
    for ((nf=1; nf<chain_length; nf++)); do native_chain+=",simple_forward"; done
    child_run_id="${run_id}-nf${chain_length}"
    echo "starting simultaneous ${chain_length}-NF chains"
    AFXDP_NATIVE_CHAIN="$native_chain" \
    AFXDP_ONVM_CHAIN_LENGTH="$chain_length" \
    RUN_ID="$child_run_id" \
        "$repo_dir/scripts/run_combined_capacity_test.sh"
    child_dir="$repo_dir/logs/stage-9/$child_run_id-capacity"
    child_csv="$child_dir/capacity-results.csv"
    [[ -s $child_csv ]] || { echo "missing $child_csv" >&2; exit 1; }
    awk -F, -v n="$chain_length" -v evidence="$child_dir" 'NR>1 {
        printf "%d,%s,%.6f,%.6f,%.6f,%s,%s,%s,%.6f,%.6f,%.6f,%s,%s,%s,%s\n",
               n,$2,$5/1e6,$11/1e6,$12/1e9,$44,$45,$46,
               $23/1e6,$29/1e6,$30/1e9,$48,$49,$50,evidence
    }' "$child_csv" >>"$csv"
done

summary="$run_dir/chain-scaling-summary.md"
{
    echo '# Simultaneous 2/3/4-NF Chain Capacity Results'
    echo
    echo "- Run: \`$run_id\`"
    echo '- Both ports were saturated simultaneously for every row.'
    echo '- Port 0: AF_XDP RX -> native simple_forward NF(s) -> AF_XDP TX; holder pointers only; rte_ring only between NFs.'
    echo '- Port 1: AF_XDP RX -> mbuf copy -> simple_forward NF(s) -> bridge -> UMEM copy -> AF_XDP TX.'
    echo '- Each chain stage has a distinct CPU. The first two NFs per port and both endpoint workers are on NUMA node 3; additional NFs use equally remote node-0/node-1 CPUs.'
    echo
    echo '| NFs/port | Wire frame | P0 offered Mpps | P0 TX Mpps | P0 TX Gb/s | P0 NF drops | P1 offered Mpps | P1 TX Mpps | P1 TX Gb/s | P1 NF drops |'
    echo '|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|'
    awk -F, 'NR>1 {printf "| %s | %s B | %.3f | %.3f | %.3f | %s | %.3f | %.3f | %.3f | %s |\n",$1,$2,$3,$4,$5,$8,$9,$10,$11,$14}' "$csv"
    echo
    echo 'Gb/s uses manager descriptor bytes and excludes Ethernet FCS, preamble/SFD, and IFG.'
} >"$summary"

if [[ -n ${SUDO_UID:-} ]]; then
    chown -R "$SUDO_UID:${SUDO_GID:-$SUDO_UID}" "$run_dir"
fi
echo "chain scaling test complete: $run_dir"
cat "$summary"
