#!/usr/bin/env bash
# Experiment-E2 PMD build selection/refusal tests. No build, root or NIC.
# Set DPDK_20_05_SOURCE to a pristine DPDK v20.05 tree to also apply the patches.
set -euo pipefail
script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../../.." && pwd)
(cd "$script_dir" && python3 -m unittest -v test_pmd_build)
(cd "$repo_dir/bench/review" && python3 -m unittest -v test_matched_pmd_selection)
echo "E2 PMD build tests: PASS"
