#!/usr/bin/env bash
set -euo pipefail
repo_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
mode=independent
config="$repo_dir/config/manager.env"
duration=0
dry_run=0
usage() {
    echo 'Usage: scripts/run_manager.sh [--mode independent|a2o|o2a|bidir|native-only|onvm-only]'
    echo '       [--config FILE] [--duration SECONDS] [--dry-run]'
}
while (($#)); do
    case $1 in
        --mode) mode=${2:?missing mode}; shift 2 ;;
        --config) config=${2:?missing config}; shift 2 ;;
        --duration) duration=${2:?missing duration}; shift 2 ;;
        --dry-run) dry_run=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 64 ;;
    esac
done
case $mode in independent|a2o|o2a|bidir|native-only|onvm-only) ;; *) usage >&2; exit 64 ;; esac
[[ $duration =~ ^[0-9]+$ ]] || { echo 'Duration must be a nonnegative integer.' >&2; exit 64; }
[[ -r $config ]] || { echo "Missing configuration: $config" >&2; exit 1; }
# shellcheck source=../config/manager.env
source "$config"
manager="$repo_dir/onvm/onvm_mgr/build/onvm_mgr_combined"
object="$repo_dir/onvm/onvm_mgr/afxdp/af_xdp_kern.o"
export AFXDP_MANAGER_CORE AFXDP_NATIVE_NF_CORES AFXDP_ONVM_NF_CORES
export AFXDP_HUGE_DIR="$HUGE_DIR" AFXDP_FILE_PREFIX="$FILE_PREFIX"
export AFXDP_CROSSCHAIN_MODE=off
args=(-d "$PORT0" -Q "$QUEUE" -N -z -f "$object" -v)
case $mode in
    native-only) args+=(-C "$NATIVE_CHAIN" --bench-native-only) ;;
    onvm-only) args+=(-D "$PORT1" -L "$ONVM_NFS" -R 10 --bench-onvm-only) ;;
    *) args+=(-D "$PORT1" -C "$NATIVE_CHAIN" -L "$ONVM_NFS" -R 10) ;;
esac
if [[ $mode == a2o || $mode == o2a || $mode == bidir ]]; then
    export AFXDP_CROSSCHAIN_MODE="$mode"
    # Full source chain followed by full target chain; each packet crosses once.
    native_nfs=1
    for ((i=0; i<${#NATIVE_CHAIN}; i++)); do [[ ${NATIVE_CHAIN:i:1} != , ]] || native_nfs=$((native_nfs+1)); done
    export AFXDP_A2O_AFTER_NATIVE=${AFXDP_A2O_AFTER_NATIVE:-$((native_nfs-1))}
    export AFXDP_A2O_TARGET_SERVICE=${AFXDP_A2O_TARGET_SERVICE:-1}
    export AFXDP_O2A_AFTER_SERVICE=${AFXDP_O2A_AFTER_SERVICE:-$ONVM_NFS}
    export AFXDP_O2A_TARGET_NATIVE=${AFXDP_O2A_TARGET_NATIVE:-0}
fi
(( duration == 0 )) || args+=(-t "$duration")
command=("$manager" -l "$CORE_LIST" -n 4 --master-lcore "$EAL_MASTER_CORE" --no-pci
    --huge-dir "$HUGE_DIR" --file-prefix "$FILE_PREFIX" -- "${args[@]}")
launch=(env "AFXDP_CROSSCHAIN_MODE=$AFXDP_CROSSCHAIN_MODE" "AFXDP_MANAGER_CORE=$AFXDP_MANAGER_CORE"
    "AFXDP_NATIVE_NF_CORES=$AFXDP_NATIVE_NF_CORES" "AFXDP_ONVM_NF_CORES=$AFXDP_ONVM_NF_CORES"
    "AFXDP_HUGE_DIR=$AFXDP_HUGE_DIR" "AFXDP_FILE_PREFIX=$AFXDP_FILE_PREFIX")
if [[ $mode == a2o || $mode == o2a || $mode == bidir ]]; then
    launch+=("AFXDP_A2O_AFTER_NATIVE=$AFXDP_A2O_AFTER_NATIVE" "AFXDP_A2O_TARGET_SERVICE=$AFXDP_A2O_TARGET_SERVICE"
        "AFXDP_O2A_AFTER_SERVICE=$AFXDP_O2A_AFTER_SERVICE" "AFXDP_O2A_TARGET_NATIVE=$AFXDP_O2A_TARGET_NATIVE")
fi
launch+=("${command[@]}")
if ((dry_run)); then
    printf '%q ' "${launch[@]}"; printf '\n'; exit 0
fi
[[ $EUID -eq 0 ]] || { echo 'Run the manager with the approved root method; --dry-run needs no privilege.' >&2; exit 77; }
[[ -x $manager && -r $object ]] || { echo 'Build the manager first with make build.' >&2; exit 1; }
[[ -d $HUGE_DIR ]] || { echo "Hugepage mount is absent: $HUGE_DIR" >&2; exit 1; }
interfaces=()
[[ $mode == onvm-only ]] || interfaces+=("$PORT0")
[[ $mode == native-only ]] || interfaces+=("$PORT1")
for interface in "${interfaces[@]}"; do
    if ip -o route show default | awk '{for(i=1;i<=NF;i++)if($i=="dev")print $(i+1)}' | grep -Fxq "$interface"; then
        echo "Refusing a default-route interface: $interface" >&2; exit 1
    fi
done
exec "${launch[@]}"
