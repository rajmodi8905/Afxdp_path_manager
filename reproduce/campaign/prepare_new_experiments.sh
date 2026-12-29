#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
# Build what the experiments of 28 December add: prepare_new_experiments.sh WORK_DIR
# Run as the repository user while no campaign runs. WORK_DIR/harness is a clean
# clone of this branch. Nothing here touches a NIC or needs root.
set -Eeuo pipefail
((EUID != 0)) || { echo 'Build as the repository user.' >&2; exit 77; }
work=$(cd "${1:?work directory}" && pwd)
harness="$work/harness"
main=/home/raj.modi/Afxdp_path_manager
source_root="$main/bench/.build/pr3-priority-20261225/source"
sdk="$main/dpdk"
exec 9<"$main/bench/results/.paper-hardware.lock"
flock -n 9 || { echo 'A campaign is running.' >&2; exit 75; }
# Each part builds on its own, so that one failure does not block the others.
generator() {
    # The traffic generator with the optional lead-in rate.
    make -j4 -C "$harness/bench/generator/capacitygen" RTE_SDK="$sdk" RTE_TARGET=x86_64-generator-linuxapp-gcc
}
router() {
    # The upstream router for XPM, linked with the ONVM library of the other NFs.
    make -C "$harness/examples/upstream/nf_router" RTE_SDK="$sdk" RTE_TARGET=x86_64-native-linuxapp-gcc \
        ONVM="$source_root/onvm" CONFIG_RTE_LIBRTE_MLX5_PMD=n
}
adapter() {
    # The adapter host and the stock NFs, against a copy of the stock build.
    if [[ ! -d $harness/bench/.build/onvm_af_xdp ]]; then
        mkdir -p "$harness/bench/.build"
        cp -a --reflink=auto "$source_root/bench/.build/onvm_af_xdp" "$harness/bench/.build/onvm_af_xdp"
    fi
    bash "$harness/bench/baselines/onvm_native_adapter/build.sh"
}
supervisor() {
    # The liveness check for the stock manager. It uses the copy that adapter() makes.
    ONVM_AFXDP_BUILD_ROOT="$harness/bench/.build/onvm_af_xdp" bash "$harness/bench/baselines/onvm_supervisor/build.sh"
}
failed=()
for part in generator router adapter supervisor; do
    # A subshell of its own keeps errexit active, which a condition would switch off.
    set +e
    (set -e; "$part")
    rc=$?
    set -e
    if ((rc)); then failed+=("$part"); echo "BUILD FAILED: $part (exit $rc)" >&2; fi
done
for file in "$harness/bench/generator/capacitygen/build/bench_capacitygen" "$harness/examples/upstream/nf_router/build/nf_router" \
    "$harness/bench/baselines/onvm_native_adapter/build/"{onvm_native_adapter_nf,payload_scan-stock,aes_encrypt-stock,nf_router-stock} \
    "$harness/bench/baselines/onvm_supervisor/build/nf_supervisor"; do
    if [[ -f $file ]]; then sha256sum "$file"; fi
done | tee "$work/new-binaries.sha256"
((${#failed[@]} == 0))
