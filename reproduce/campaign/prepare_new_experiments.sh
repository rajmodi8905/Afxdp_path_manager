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
fastpoll() {
    # The adapter's manager and forwarding NF with XPM's polling intervals, for the crash test.
    # Its starting point is checked against the stock forwarding NF, which the queue also uses.
    local nf=bench/baselines/open_netvm/build
    [[ -d $harness/$nf ]] || cp -a "$source_root/$nf" "$harness/$nf"
    ONVM_AFXDP_BUILD_ROOT="$harness/bench/.build/onvm_af_xdp" bash "$harness/bench/baselines/onvm_af_xdp/setup_fastpoll.sh"
}
failed=()
# Parts of one group do not depend on each other and run at the same time, each with its own log.
for group in 'generator router adapter' 'supervisor fastpoll'; do
    pids=() names=()
    for part in $group; do
        [[ " ${PARTS:-generator router adapter supervisor fastpoll} " == *" $part "* ]] || continue
        (set -e; "$part") >"$work/prepare-$part.log" 2>&1 &
        pids+=($!) names+=("$part")
    done
    for i in "${!pids[@]}"; do
        rc=0
        wait "${pids[i]}" || rc=$?
        if ((rc)); then failed+=("${names[i]}"); echo "BUILD FAILED: ${names[i]} (exit $rc), see prepare-${names[i]}.log" >&2; fi
    done
done
for file in "$harness/bench/generator/capacitygen/build/bench_capacitygen" "$harness/examples/upstream/nf_router/build/nf_router" \
    "$harness/bench/baselines/onvm_native_adapter/build/"{onvm_native_adapter_nf,payload_scan-stock,aes_encrypt-stock,nf_router-stock} \
    "$harness/bench/baselines/onvm_supervisor/build/nf_supervisor" \
    "$harness/bench/.build/onvm_af_xdp/pmd/fixed-fastpoll/"{upstream/onvm/onvm_mgr/build/onvm_mgr,nf/amma_onvm_l2fwd}; do
    if [[ -f $file ]]; then sha256sum "$file"; fi
done | tee "$work/new-binaries.sha256"
((${#failed[@]} == 0))
