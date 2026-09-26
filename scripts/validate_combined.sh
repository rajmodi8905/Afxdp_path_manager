#!/usr/bin/env bash
set -euo pipefail

repo_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
stage=${STAGE:-0}
run_id=${RUN_ID:-$(date -u +%Y%m%dT%H%M%SZ)}
log_dir=${LOG_DIR:-"$repo_dir/logs/stage-$stage/$run_id"}
port0=${AFXDP_PORT0:-enp129s0f0np0}
port1=${AFXDP_PORT1:-enp129s0f1np1}
queue=${AFXDP_QUEUE:-0}
action=${1:-inspect}

mkdir -p "$log_dir"
exec > >(tee -a "$log_dir/driver.log") 2>&1

run_capture() {
    local name=$1
    shift
    echo "[$name] command: $*"
    set +e
    "$@" >"$log_dir/$name.stdout" 2>"$log_dir/$name.stderr"
    local rc=$?
    set -e
    printf '%s\n' "$rc" >"$log_dir/$name.exitcode"
    echo "[$name] exit: $rc"
    return 0
}

record_interface() {
    local iface=$1
    if [[ ! -d "/sys/class/net/$iface" ]]; then
        echo "missing required interface: $iface" >&2
        return 1
    fi
    run_capture "${iface}.ip-link" ip -details link show dev "$iface"
    run_capture "${iface}.driver" ethtool -i "$iface"
    run_capture "${iface}.channels" ethtool -l "$iface"
    run_capture "${iface}.queues" find "/sys/class/net/$iface/queues" -maxdepth 1 -type d -printf '%f\n'
    run_capture "${iface}.numa" cat "/sys/class/net/$iface/device/numa_node"
    run_capture "${iface}.pci" readlink -f "/sys/class/net/$iface/device"
}

{
    echo "stage=$stage"
    echo "run_id=$run_id"
    echo "port0=$port0"
    echo "port1=$port1"
    echo "queue=$queue"
    echo "action=$action"
} >"$log_dir/manifest.env"

run_capture git-revision git -C "$repo_dir" rev-parse HEAD
run_capture git-status git -C "$repo_dir" status --short
run_capture kernel uname -a
run_capture compiler gcc --version
run_capture lscpu lscpu
run_capture meminfo sh -c "grep -E 'HugePages|Hugepagesize' /proc/meminfo"
run_capture numa-hugepages find /sys/devices/system/node -path '*/hugepages/hugepages-*/*' -type f -maxdepth 6 -exec sh -c 'echo \"$1=$(cat \"$1\")\"' sh '{}' \;
run_capture xdp-before ip -details link show
run_capture bpftool-before bpftool net
record_interface "$port0"
record_interface "$port1"
run_capture forbidden-paths "$repo_dir/scripts/check_combined_forbidden_paths.sh"
run_capture helper-units "$repo_dir/scripts/test_afxdp_units.sh"
run_capture combined-mbuf-units env MAKEFLAGS=-e CONFIG_RTE_LIBRTE_MLX5_PMD=n \
    "$repo_dir/scripts/test_combined_mbuf.sh"
run_capture crosschain-ipc-units env MAKEFLAGS=-e CONFIG_RTE_LIBRTE_MLX5_PMD=n \
    AFXDP_CROSSCHAIN_MODE=off "$repo_dir/scripts/test_crosschain_ipc.sh"

if [[ $action == inspect ]]; then
    echo "inspection complete: $log_dir"
    exit 0
fi

if [[ $action != build ]]; then
    echo "usage: $0 [inspect|build]" >&2
    echo "Host-mutating launch/hugepage operations are intentionally separate and require explicit approval." >&2
    exit 2
fi

run_capture bpf-clean make -C "$repo_dir/onvm/onvm_mgr/afxdp" clean
run_capture bpf-build make -C "$repo_dir/onvm/onvm_mgr/afxdp"
run_capture combined-clean make -e -C "$repo_dir/onvm/onvm_mgr" clean \
    MODE=COMBINED RTE_SDK="$repo_dir/dpdk" RTE_TARGET=x86_64-native-linuxapp-gcc \
    CONFIG_RTE_LIBRTE_MLX5_PMD=n
run_capture combined-release-build make -e -C "$repo_dir/onvm/onvm_mgr" -j2 \
    MODE=COMBINED RTE_SDK="$repo_dir/dpdk" RTE_TARGET=x86_64-native-linuxapp-gcc \
    CONFIG_RTE_LIBRTE_MLX5_PMD=n
run_capture combined-validation-clean make -e -C "$repo_dir/onvm/onvm_mgr" clean \
    MODE=COMBINED RTE_SDK="$repo_dir/dpdk" RTE_TARGET=x86_64-native-linuxapp-gcc \
    CONFIG_RTE_LIBRTE_MLX5_PMD=n
run_capture combined-validation-build make -e -C "$repo_dir/onvm/onvm_mgr" -j2 \
    MODE=COMBINED VALIDATION=1 RTE_SDK="$repo_dir/dpdk" \
    RTE_TARGET=x86_64-native-linuxapp-gcc CONFIG_RTE_LIBRTE_MLX5_PMD=n
run_capture onvm-helper-build make -e -C "$repo_dir/onvm/lib" -j2 \
    RTE_SDK="$repo_dir/dpdk" RTE_TARGET=x86_64-native-linuxapp-gcc \
    CONFIG_RTE_LIBRTE_MLX5_PMD=n
run_capture onvm-nflib-build make -e -C "$repo_dir/onvm/onvm_nflib" -j2 \
    RTE_SDK="$repo_dir/dpdk" RTE_TARGET=x86_64-native-linuxapp-gcc \
    CONFIG_RTE_LIBRTE_MLX5_PMD=n
run_capture simple-forward-build make -e -C "$repo_dir/examples/simple_forward" -j2 \
    RTE_SDK="$repo_dir/dpdk" RTE_TARGET=x86_64-native-linuxapp-gcc \
    CONFIG_RTE_LIBRTE_MLX5_PMD=n
run_capture bridge-build make -e -C "$repo_dir/examples/bridge" -j2 \
    RTE_SDK="$repo_dir/dpdk" RTE_TARGET=x86_64-native-linuxapp-gcc \
    CONFIG_RTE_LIBRTE_MLX5_PMD=n

for required_step in \
    forbidden-paths \
    helper-units \
    combined-mbuf-units \
    crosschain-ipc-units \
    bpf-clean \
    bpf-build \
    combined-release-build \
    combined-validation-clean \
    combined-validation-build \
    onvm-helper-build \
    onvm-nflib-build \
    simple-forward-build \
    bridge-build; do
    if [[ $(cat "$log_dir/$required_step.exitcode") != 0 ]]; then
        echo "$required_step failed; see $log_dir" >&2
        exit 1
    fi
done

echo "build evidence complete: $log_dir"
