#!/usr/bin/env bash
set -euo pipefail
repo_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
export ONVM_HOME="$repo_dir"
export RTE_SDK=${RTE_SDK:-"$repo_dir/dpdk"}
export RTE_TARGET=${RTE_TARGET:-x86_64-native-linuxapp-gcc}
export MAKEFLAGS="${MAKEFLAGS:-} -e"
export CONFIG_RTE_LIBRTE_MLX5_PMD=n
"$repo_dir/scripts/check_combined_forbidden_paths.sh"
"$repo_dir/scripts/test_afxdp_units.sh"
bash "$repo_dir/scripts/test_chain_layout.sh"
bash "$repo_dir/scripts/test_core_plan.sh"
"$repo_dir/scripts/test_combined_mbuf.sh"
"$repo_dir/scripts/test_crosschain_ipc.sh"
python3 "$repo_dir/analysis/results.py" --check
python3 "$repo_dir/analysis/ab_results.py" --check
python3 "$repo_dir/analysis/review_evidence.py"
python3 -m unittest discover -s "$repo_dir/tests" -p 'test_*.py'
echo 'All local tests passed; no hardware traffic was generated.'
