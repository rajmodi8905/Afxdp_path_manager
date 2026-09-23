#!/usr/bin/env bash
set -euo pipefail

if [[ ${EUID} -eq 0 ]]; then
    echo "Build as the normal repository user, not root." >&2
    exit 77
fi

repo_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
run_id=${RUN_ID:-$(date -u +%Y%m%dT%H%M%SZ)}
log_dir=${LOG_DIR:-"$repo_dir/logs/stage-9/$run_id-release-build"}
rte_sdk="$repo_dir/dpdk"
rte_target=x86_64-native-linuxapp-gcc
mkdir -p "$log_dir"
exec > >(tee -a "$log_dir/driver.log") 2>&1

run_step() {
    local name=$1
    shift
    echo "[$name] command: $*"
    set +e
    "$@" >"$log_dir/$name.stdout" 2>"$log_dir/$name.stderr"
    local rc=$?
    set -e
    printf '%s\n' "$rc" >"$log_dir/$name.exitcode"
    echo "[$name] exit: $rc"
    (( rc == 0 )) || { echo "$name failed; see $log_dir" >&2; exit "$rc"; }
}

run_step forbidden-paths "$repo_dir/scripts/check_combined_forbidden_paths.sh"
run_step helper-units "$repo_dir/scripts/test_afxdp_units.sh"
run_step combined-mbuf-units env MAKEFLAGS=-e CONFIG_RTE_LIBRTE_MLX5_PMD=n \
    "$repo_dir/scripts/test_combined_mbuf.sh"
run_step bpf-clean make -C "$repo_dir/onvm/onvm_mgr/afxdp" clean
run_step bpf-build make -C "$repo_dir/onvm/onvm_mgr/afxdp"
run_step onvm-helper make -e -C "$repo_dir/onvm/lib" -j2 \
    RTE_SDK="$rte_sdk" RTE_TARGET="$rte_target" CONFIG_RTE_LIBRTE_MLX5_PMD=n
run_step onvm-nflib make -e -C "$repo_dir/onvm/onvm_nflib" -j2 \
    RTE_SDK="$rte_sdk" RTE_TARGET="$rte_target" CONFIG_RTE_LIBRTE_MLX5_PMD=n
run_step simple-forward make -e -C "$repo_dir/examples/simple_forward" -j2 \
    RTE_SDK="$rte_sdk" RTE_TARGET="$rte_target" CONFIG_RTE_LIBRTE_MLX5_PMD=n
run_step bridge make -e -C "$repo_dir/examples/bridge" -j2 \
    RTE_SDK="$rte_sdk" RTE_TARGET="$rte_target" CONFIG_RTE_LIBRTE_MLX5_PMD=n
run_step combined-clean make -e -C "$repo_dir/onvm/onvm_mgr" clean \
    MODE=COMBINED RTE_SDK="$rte_sdk" RTE_TARGET="$rte_target" CONFIG_RTE_LIBRTE_MLX5_PMD=n
run_step combined-release make -e -C "$repo_dir/onvm/onvm_mgr" -j2 \
    MODE=COMBINED RTE_SDK="$rte_sdk" RTE_TARGET="$rte_target" CONFIG_RTE_LIBRTE_MLX5_PMD=n

manager="$repo_dir/onvm/onvm_mgr/build/onvm_mgr_combined"
[[ -x $manager ]] || { echo "release manager was not created" >&2; exit 1; }
if ! grep -Fqx 'AFXDP_BUILD_MODE=release' < <(strings "$manager"); then
    echo "release build is missing its release-mode marker" >&2
    exit 1
fi
if grep -Fqx 'AFXDP_BUILD_MODE=validation' < <(strings "$manager"); then
    echo "release build unexpectedly contains validation instrumentation" >&2
    exit 1
fi
sha256sum "$manager" "$repo_dir/onvm/onvm_mgr/afxdp/af_xdp_kern.o" \
    >"$log_dir/artifacts.sha256"
echo "release build complete: $manager"
echo "release build evidence: $log_dir"
