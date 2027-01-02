#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
# Outstanding measurements from the third review. Run as root, in a transient
# systemd unit, so that the sequence does not depend on a login session:
#   run_review3_queue.sh qualify|run WORK_DIR [STAGE...]
# Named stages limit the run to those stages, for example to resume a queue.
# WORK_DIR/harness is a clean clone of this branch. The adapter and ONVM stages
# use the unchanged tree and binaries of the 25 December campaign.
set -Eeuo pipefail
export LC_ALL=C TZ=Asia/Kolkata PYTHONDONTWRITEBYTECODE=1
mode=${1:?qualify or run}
work=$(cd "${2:?work directory}" && pwd)
only=("${@:3}")
main=/home/raj.modi/Afxdp_path_manager
prior="$main/bench/.build/pr3-priority-20261225"
source_root="$prior/source"
harness="$work/harness"
campaign="$harness/reproduce/campaign"
sdk="$main/dpdk"
flash="$main/bench/.build/flash_vanilla"
paired="$source_root/bench/results/p5-deployment/inputs/paired.env"
standalone="$work/standalone.env"
binaries="$prior/reference-inputs"
export COMPACT_DEADLINE=${COMPACT_DEADLINE:?set the last start time in epoch seconds}
export AFXDP_BASELINE_DPDK_SDK="$sdk" RTE_SDK="$sdk"
export BENCH_XDP_SOCKET_AUDIT_LIB="$prior/reference-build/socket-audit.so"
# Name the kernel on purpose: rates of different kernels are not comparable.
kernel=${EXPECTED_KERNEL:-6.8.0-149-generic}
status="$work/status.tsv"
stage=setup
note() { printf '%s\t%s\t%s\t%s\n' "$(date -Is)" "$mode" "$stage" "$1" >>"$status"; }
# On this host the empty hub usb3 can loop in runtime suspend and take a whole
# generator CPU. Keep it awake for the queue and restore its policy afterwards.
usb_power=/sys/bus/usb/devices/usb3/power/control
finish() {
    local rc=$?
    if [[ $mode == run ]]; then printf 'auto\n' >"$usb_power"; note "usb3=$(cat "$usb_power")"; fi
    note "exit=$rc"
    exit "$rc"
}
trap finish EXIT

repos=("$harness" "$source_root" "$sdk")
adapter_build="$harness/bench/.build/onvm_af_xdp"   # copy with the adapter of this branch
for base in {"$source_root/bench/.build/onvm_af_xdp","$adapter_build"}{,/pmd/fixed,/pmd/fixed-fastpoll}; do
    repos+=("$base/upstream" "$base/upstream/dpdk")
done
export GIT_CONFIG_COUNT="${#repos[@]}"
for i in "${!repos[@]}"; do export "GIT_CONFIG_KEY_$i=safe.directory" "GIT_CONFIG_VALUE_$i=${repos[i]}"; done

# A follow-up queue starts after the named unit, including its stop step, ends.
if [[ -n ${WAIT_FOR_UNIT:-} ]]; then
    until [[ $(systemctl is-active "$WAIT_FOR_UNIT") =~ ^(inactive|failed|unknown)$ ]]; do sleep 20; done
    sleep 30
fi
# Held for the whole queue, on the lock every campaign on this host uses.
exec 9>"$main/bench/results/.paper-hardware.lock"
flock -n 9

preflight() {
    [[ $(date +%s) -lt $COMPACT_DEADLINE ]] || { echo 'Deadline reached'; return 1; }
    [[ $(uname -r) == "$kernel" ]] || { echo "Kernel is not $kernel"; return 1; }
    awk '/^MemAvailable:/ {exit !($2 >= 32*1024*1024)}' /proc/meminfo || { echo 'Low memory'; return 1; }
    [[ $(df -Pk "$work" | awk 'NR==2 {print $4}') -ge $((${MIN_FREE_GB:-50}*1024*1024)) ]] || { echo 'Low disk'; return 1; }
    [[ $(ip -o route show default | awk '{print $5}' | sort -u) == enp68s0f0np0 ]] || { echo 'Route changed'; return 1; }
    if pgrep -x 'onvm_mgr|onvm_mgr_combin|bench_capacityg|iperf3|testpmd|dpdk-testpmd|xdpsock|l2fwd' >/dev/null; then
        echo 'Conflicting benchmark process'; return 1
    fi
    for interface in enp129s0f0np0 enp129s0f1np1; do
        ethtool --show-priv-flags "$interface" | grep -Eq '^xdp_tx_mpwqe *: on' || { echo "Driver flag off on $interface"; return 1; }
    done
    [[ $(cat "$usb_power") == on ]] || { echo 'usb3 may loop in runtime suspend'; return 1; }
    python3 -I - <<'PYBUSY' || return 1
import time
def busy():
    rows = {}
    for line in open('/proc/stat'):
        name, *values = line.split()
        if name[:3] == 'cpu' and name[3:].isdigit() and 1 <= int(name[3:]) <= 31:
            values = list(map(int, values[:8]))
            rows[name] = (sum(values), sum(values) - values[3] - values[4])
    return rows
first = busy(); time.sleep(3); last = busy()
load = {cpu: (last[cpu][1] - first[cpu][1]) / max(1, last[cpu][0] - first[cpu][0]) for cpu in last}
high = {cpu: round(value, 2) for cpu, value in load.items() if value > .3}
if high:
    raise SystemExit(f'Benchmark CPUs are busy before the stage: {high}')
PYBUSY
    BENCH_CONFIG="$paired" "$harness/bench/common/xdp.sh" assert-clean "$results/preflight" || return 1
    [[ -d /run/dpdk ]] || install -d -m 0755 /run/dpdk
}

# Short background activity must not cancel an unattended queue.
await_clean_host() {
    local try
    for try in {1..15}; do
        if preflight; then return 0; fi
        [[ $(date +%s) -lt $COMPACT_DEADLINE ]] || return 1
        sleep 60
    done
    return 1
}
# One failed stage must not lose the later ones, unless the host is not clean.
run_stage() {
    stage=$1; shift
    if ((${#only[@]})) && [[ " ${only[*]} " != *" $stage "* ]]; then return 0; fi
    note started
    await_clean_host || { note 'preflight failed'; exit 1; }
    if "$@" >>"$work/$stage.log" 2>&1; then note complete; else note failed; fi
}
in_source() {
    env XPM_HARNESS="$source_root" XPM_ADAPTER_HARNESS="$source_root" XPM_RESULTS="$source_root/bench/results" \
        XPM_ADAPTER_INPUTS="$prior/inputs" XPM_CAMPAIGN="$source_results" python3 -B "$@"
}
in_harness() {
    env XPM_HARNESS="$harness" XPM_ADAPTER_HARNESS="$harness" XPM_RESULTS="$harness/bench/results" \
        XPM_ADAPTER_INPUTS="$prior/inputs" XPM_CAMPAIGN="$results" python3 -B "$@"
}
suffix=; extra=()
if [[ $mode == qualify ]]; then suffix=-qualify; extra=(--qualify-only); fi
source_results="$source_root/bench/results/revision-review3$suffix"
results="$harness/bench/results/review3$suffix"
mkdir -p "$source_results" "$results"
# The mixed-chain launcher takes its NFs from the harness tree. Use the ones
# built with the 25 December manager.
for nf in simple_forward bridge upstream/payload_scan upstream/aes_encrypt; do ln -sfn "$source_root/examples/$nf/build" "$harness/examples/$nf/build"; done
[[ -e $harness/bench/baselines/open_netvm/build ]] ||
    ln -s "$source_root/bench/baselines/open_netvm/build" "$harness/bench/baselines/open_netvm/build"
cd "$work"

adapter() { in_source "$campaign/run_adapter_session.py" --session "$1" --output "$source_results/e2-session-$1" "${extra[@]}"; }
inline_copy() {
    in_harness "$campaign/run_egress_inline.py" --output "$results/egress-inline" --inputs "$binaries" --profile "$paired" \
        --xdpsock "$prior/reference-build/xdpsock/xdpsock" --implementation "$source_root" \
        --predictions "$harness/reproduce/inputs/egress-inline-predictions.json" "${extra[@]}"
}
modern() {
    local budget=$1; shift
    in_harness "$campaign/run_hardware_reference.py" --variant modern_afxdp_loop --busy-budget "$budget" --session 1 \
        --output "$results/modern-loop-budget$budget" --inputs "$binaries" --profile "$paired" \
        --binary "$prior/reference-build/dpdk-24.11/build/app/dpdk-testpmd" --qualification-sizes 64 1518 "$@"
}
xdpsock_128() {
    in_harness "$campaign/run_hardware_reference.py" --variant xdpsock_l2fwd --session 1 --output "$results/xdpsock-128" \
        --inputs "$binaries" --profile "$paired" --binary "$prior/reference-build/xdpsock/xdpsock" \
        --sizes 128 --qualification-sizes 128 --seed-pps 3300000
}
mlx5_1024() {
    in_harness "$campaign/run_hardware_reference.py" --variant testpmd_macswap --session 1 --output "$results/mlx5-macswap-1024" \
        --inputs "$binaries" --profile "$paired" --binary "$sdk/x86_64-generator-linuxapp-gcc/app/testpmd" \
        --sizes 1024 --qualification-sizes 1024 --seed-pps 7500000
}
onvm() {
    BENCH_ONVM_AFXDP_PMD=fixed in_source "$campaign/run_additional.py" matched --baseline-kind onvm-af-xdp --length "$1" \
        --session 1 --output "$source_results/onvm-pmd-$1nf" --sdk "$sdk" --inputs "$prior/inputs"
}
flash() {
    in_harness "$campaign/run_flash_native.py" --output "$results/flash-native" --inputs "$binaries" --profile "$standalone" \
        --flash "$flash" --implementation "$source_root" "${extra[@]}"
}

# XPM's single-kind chains with the redirect-only program its peers attach.
same_program() {
    in_harness "$campaign/run_same_program.py" --group "$1" --session "${2:-1}" --output "$results/same-program-$1${2:+-s$2}" --inputs "$binaries" \
        --profile "$standalone" --flash "$flash" --baseline "$source_root/bench/.build/onvm_af_xdp" \
        --implementation "$source_root" "${extra[@]}"
}
# The adapter session again, with the driver's copy of small frames disabled.
# Only frames of at most 256 B can take that path.
inline_copy_flag() {
    local interface try
    for interface in enp129s0f0np0 enp129s0f1np1; do ethtool --set-priv-flags "$interface" xdp_tx_mpwqe "$1" || return 1; done
    for try in {1..60}; do
        if [[ $(cat /sys/class/net/enp129s0f0np0/operstate) == up && $(cat /sys/class/net/enp129s0f1np1/operstate) == up ]]; then break; fi
        sleep .5
    done
    sleep 3
    for interface in enp129s0f0np0 enp129s0f1np1; do
        ethtool --show-priv-flags "$interface" | grep -Eq "^xdp_tx_mpwqe *: $1" || return 1
    done
}
adapter_without_copy() {
    local rc=0
    inline_copy_flag off || { inline_copy_flag on; return 1; }
    in_source "$campaign/run_adapter_session.py" --session 4 --sizes 64 128 \
        --output "$source_results/e2-session-4-no-inline" || rc=$?
    for interface in enp129s0f0np0 enp129s0f1np1; do
        ethtool --show-priv-flags "$interface" | grep -Eq '^xdp_tx_mpwqe *: off' || { echo 'Driver flag changed during the stage'; rc=1; }
    done
    inline_copy_flag on || rc=1
    return "$rc"
}

# Experiments of 28 December. prepare_new_experiments.sh builds their binaries.
new_generator="$harness/bench/generator/capacitygen/build/bench_capacitygen"
copy_states() {
    in_harness "$campaign/run_copy_states.py" --output "$results/copy-states" --inputs "$binaries" --profile "$paired" \
        --generator "$new_generator" --implementation "$source_root" \
        --predictions "$harness/reproduce/inputs/copy-state-predictions.json" "${extra[@]}"
}
descriptors() {
    in_harness "$campaign/run_descriptor_sizes.py" --plan "$1" --output "$results/descriptor-$1" --inputs "$binaries" --profile "$paired" \
        --baseline "$adapter_build" --implementation "$source_root" \
        --predictions "$harness/reproduce/inputs/descriptor-${1%s}-predictions.json" "${extra[@]}"
}
program_cost() {
    in_harness "$campaign/run_program_cost.py" --output "$results/program-cost" --inputs "$binaries" --profile "$paired" \
        --baseline "$adapter_build" --implementation "$source_root" \
        --predictions "$harness/reproduce/inputs/program-cost-predictions.json" "${extra[@]}"
}
nf_cost() {
    in_harness "$campaign/run_nf_cost.py" --output "$results/nf-cost" --inputs "$binaries" --profile "$paired" \
        --baseline "$adapter_build" --implementation "$source_root" \
        --predictions "$harness/reproduce/inputs/nf-cost-predictions.json" "${extra[@]}"
}
# real_chain NF [RESULT_NAME] [EXTRA...]
real_chain() {
    local second=$1 name=${2:-real-chain-$1}; shift; shift || true
    in_harness "$campaign/run_adapter_workload.py" --second "$second" --output "$results/$name" --inputs "$binaries" \
        --profile "$paired" --baseline "$adapter_build" --implementation "$source_root" \
        --manager "$binaries/onvm_mgr_combined" "$@" "${extra[@]}"
}
scan_depth() {
    in_harness "$campaign/run_scan_depth.py" --output "$results/scan-depth" --inputs "$binaries" --profile "$paired" \
        --baseline "$adapter_build" --implementation "$source_root" --manager "$binaries/onvm_mgr_combined" \
        --predictions "$harness/reproduce/inputs/scan-depth-predictions.json" "${extra[@]}"
}
capacity() {
    local name=$1; shift
    in_harness "$campaign/run_capacity.py" --output "$results/$name" --inputs "$binaries" --profile "$paired" \
        --baseline "$adapter_build" --implementation "$source_root" --cells "$@" \
        --predictions "$harness/reproduce/inputs/capacity-predictions.json" "${extra[@]}"
}
adapter_crash_new_id() {
    in_harness "$campaign/run_adapter_crash.py" --output "$results/adapter-crash-new-id" --inputs "$binaries" --profile "$paired" \
        --baseline "$adapter_build" --new-instance "${extra[@]}"
}
adapter_crash_new_core() {
    in_harness "$campaign/run_adapter_crash.py" --output "$results/adapter-crash-new-core" --inputs "$binaries" --profile "$paired" \
        --baseline "$adapter_build" --new-instance --spare-core 29 "${extra[@]}"
}
# The same failure on XPM and on the adapter, with and without a liveness check.
matched_crash() {
    in_harness "$campaign/run_matched_crash.py" --output "$results/matched-crash" --inputs "$binaries" --profile "$paired" \
        --baseline "$adapter_build" --implementation "$source_root" \
        --predictions "$harness/reproduce/inputs/matched-crash-predictions.json" "${extra[@]}"
}
# Both ports' shared interrupt core on the NIC's NUMA node, for every system.
local_irq() {
    in_harness "$campaign/run_local_irq.py" --output "$results/local-irq" --inputs "$binaries" --profile "$paired" \
        --baseline "$adapter_build" --implementation "$source_root" \
        --predictions "$harness/reproduce/inputs/local-irq-predictions.json" "${extra[@]}"
}
# The XPM worker that makes room for the local interrupts, then XPM against both adapters.
xpm_layout() {
    in_harness "$campaign/run_xpm_layout.py" --output "$results/xpm-layout" --inputs "$binaries" --profile "$paired" \
        --baseline "$adapter_build" --implementation "$source_root" \
        --predictions "$harness/reproduce/inputs/xpm-layout-predictions.json" "${extra[@]}"
}
# Part 2 at the sizes that were left when /run filled up on 29 December, with the layout chosen before.
xpm_layout_rest() {
    in_harness "$campaign/run_xpm_layout.py" --output "$results/xpm-layout-rest" --inputs "$binaries" --profile "$paired" \
        --baseline "$adapter_build" --implementation "$source_root" --sizes 64 1024 512 \
        --choice "$harness/reproduce/inputs/xpm-layout-choice.json" \
        --predictions "$harness/reproduce/inputs/xpm-layout-predictions.json" "${extra[@]}"
}
# An OpenNetVM crash ended the second half too. The adapter test below covers 64 B, so two sizes are left.
xpm_layout_sizes() {
    in_harness "$campaign/run_xpm_layout.py" --output "$results/xpm-layout-sizes" --inputs "$binaries" --profile "$paired" \
        --baseline "$adapter_build" --implementation "$source_root" --sizes 1024 512 \
        --choice "$harness/reproduce/inputs/xpm-layout-choice.json" \
        --predictions "$harness/reproduce/inputs/xpm-layout-predictions.json" "${extra[@]}"
}
# The same search over core layouts for both adapters, then all three in their best layout.
adapter_layout() {
    in_harness "$campaign/run_adapter_layout.py" --output "$results/adapter-layout" --inputs "$binaries" --profile "$paired" \
        --baseline "$adapter_build" --implementation "$source_root" --choice "$harness/reproduce/inputs/xpm-layout-choice.json" \
        --predictions "$harness/reproduce/inputs/adapter-layout-predictions.json" "${extra[@]}"
}
# Added work and real NFs with every system in the layout chosen for it.
best_layouts() {
    in_harness "$campaign/run_best_layouts.py" --output "$results/best-layouts" --inputs "$binaries" --profile "$paired" \
        --baseline "$adapter_build" --implementation "$source_root" --manager "$binaries/onvm_mgr_combined" \
        --choice "$harness/reproduce/inputs/xpm-layout-choice.json" --adapter-choice "$harness/reproduce/inputs/adapter-layout-choice.json" \
        --predictions "$harness/reproduce/inputs/best-layouts-predictions.json" "${extra[@]}"
}
# Why copying stops under overload in XPM's best layout: core layout or offered rate.
copy_layout() {
    in_harness "$campaign/run_copy_layout.py" --output "$results/copy-layout" --inputs "$binaries" --profile "$paired" \
        --baseline "$adapter_build" --implementation "$source_root" --choice "$harness/reproduce/inputs/xpm-layout-choice.json"
}
# The same layout and overload with transfer and a slow native NF.
slow_nf_layout() {
    in_harness "$campaign/run_slow_nf_layout.py" --output "$results/slow-nf-layout" --inputs "$binaries" --profile "$paired" \
        --baseline "$adapter_build" --implementation "$source_root" --choice "$harness/reproduce/inputs/xpm-layout-choice.json"
}
# The best layouts of all three systems again, in a second session.
layout_session_2() {
    in_harness "$campaign/run_xpm_layout.py" --session 2 --output "$results/layout-session-2" --inputs "$binaries" --profile "$paired" \
        --baseline "$adapter_build" --implementation "$source_root" --sizes 1518 1024 512 64 \
        --choice "$harness/reproduce/inputs/xpm-layout-choice.json" \
        --predictions "$harness/reproduce/inputs/layout-session-2-predictions.json" "${extra[@]}"
}
# The sizes that were left when a changed route metric ended session 2. 512 B had no confirmed rate for XPM yet.
layout_session_2_rest() {
    in_harness "$campaign/run_xpm_layout.py" --session 2 --output "$results/layout-session-2-rest" --inputs "$binaries" --profile "$paired" \
        --baseline "$adapter_build" --implementation "$source_root" --sizes 64 512 \
        --choice "$harness/reproduce/inputs/xpm-layout-choice.json" \
        --predictions "$harness/reproduce/inputs/layout-session-2-predictions.json" "${extra[@]}"
}
# The inspecting XDP program in XPM's best layout, with the redirect program and both adapters.
classifier_layout() {
    in_harness "$campaign/run_classifier_layout.py" --output "$results/classifier-layout" --inputs "$binaries" --profile "$paired" \
        --baseline "$adapter_build" --implementation "$source_root" --choice "$harness/reproduce/inputs/xpm-layout-choice.json" \
        --predictions "$harness/reproduce/inputs/classifier-layout-predictions.json" "${extra[@]}"
}
# The matched crash with equal polling intervals in both systems.
crash_polling() {
    in_harness "$campaign/run_matched_crash.py" --polling --output "$results/crash-polling" --inputs "$binaries" --profile "$paired" \
        --baseline "$adapter_build" --implementation "$source_root" \
        --predictions "$harness/reproduce/inputs/crash-polling-predictions.json" "${extra[@]}"
}
# Packing counts that no earlier usable trial covered.
packing_counts() {
    in_harness "$campaign/run_packing_counts.py" --output "$results/packing-counts" --inputs "$binaries" --profile "$paired" \
        --baseline "$adapter_build" --implementation "$source_root" --choice "$harness/reproduce/inputs/xpm-layout-choice.json" \
        --predictions "$harness/reproduce/inputs/packing-count-predictions.json" "${extra[@]}"
}
by_cost=(1518:200 1518:400 1518:600)
by_size=(1518 1024 512 64 256 128)
adapter_crash() {
    in_harness "$campaign/run_adapter_crash.py" --output "$results/adapter-crash" --inputs "$binaries" --profile "$paired" \
        --baseline "$adapter_build" "${extra[@]}"
}

note "started kernel=$(uname -r)"
if [[ $mode == run ]]; then printf 'on\n' >"$usb_power"; sleep 5; fi
if [[ $mode == qualify ]]; then
    run_stage qualify-adapter adapter 2
    run_stage qualify-inline inline_copy
    run_stage qualify-flash flash
    run_stage qualify-modern0 modern 0 --sizes 64 --fixed-rate-pps 500000
    run_stage qualify-modern32 modern 32 --qualify-only
    run_stage qualify-copy-states copy_states
    run_stage qualify-program-cost program_cost
    run_stage qualify-descriptor-sizes descriptors sizes
    run_stage qualify-descriptor-blocks descriptors blocks
    for group in onvm-1nf onvm-4nf native-1nf; do run_stage "qualify-same-program-$group-s2" same_program "$group" 2; done
    run_stage qualify-nf-cost nf_cost
    run_stage qualify-real-chain-router real_chain nf_router
    run_stage qualify-real-chain-aes real_chain aes_encrypt
    run_stage qualify-real-chain-aes-64 real_chain aes_encrypt real-chain-aes-64 --sizes 64
    run_stage qualify-adapter-crash adapter_crash
    run_stage qualify-scan-depth scan_depth
    run_stage qualify-adapter-crash-new-id adapter_crash_new_id
    run_stage qualify-adapter-crash-new-core adapter_crash_new_core
    run_stage qualify-matched-crash matched_crash
    run_stage qualify-local-irq local_irq
    run_stage qualify-xpm-layout xpm_layout
    run_stage qualify-xpm-layout-rest xpm_layout_rest
    run_stage qualify-xpm-layout-sizes xpm_layout_sizes
    run_stage qualify-adapter-layout adapter_layout
    run_stage qualify-best-layouts best_layouts
    run_stage qualify-crash-polling crash_polling
    run_stage qualify-packing-counts packing_counts
    run_stage qualify-layout-session-2 layout_session_2
    run_stage qualify-layout-session-2-rest layout_session_2_rest
    run_stage qualify-classifier-layout classifier_layout
    run_stage qualify-capacity-by-cost capacity capacity-by-cost "${by_cost[@]}"
    run_stage qualify-capacity-by-size capacity capacity-by-size "${by_size[@]}"
else
    run_stage adapter-session-2 adapter 2
    run_stage egress-inline inline_copy
    # The 26 December runs of these four references shared a generator CPU with
    # the suspend loop, so they are measured again.
    run_stage modern-budget32 modern 32 --seed-pps 1500000
    run_stage modern-budget0 modern 0 --seed-pps 1500000
    run_stage mlx5-1024 mlx5_1024
    run_stage xdpsock-128 xdpsock_128
    run_stage onvm-pmd-1nf onvm 1
    run_stage flash-native flash
    run_stage adapter-session-3 adapter 3
    run_stage onvm-pmd-4nf onvm 4
    run_stage same-program-onvm-1nf same_program onvm-1nf
    run_stage same-program-onvm-4nf same_program onvm-4nf
    run_stage same-program-native-1nf same_program native-1nf
    run_stage adapter-session-4-no-inline adapter_without_copy
    run_stage copy-states copy_states
    run_stage program-cost program_cost
    run_stage descriptor-sizes descriptors sizes
    run_stage descriptor-blocks descriptors blocks
    for group in onvm-1nf onvm-4nf native-1nf; do run_stage "same-program-$group-s2" same_program "$group" 2; done
    run_stage nf-cost nf_cost
    run_stage scan-depth scan_depth
    run_stage real-chain-router real_chain nf_router
    run_stage adapter-crash adapter_crash
    run_stage real-chain-aes real_chain aes_encrypt
    # The first run ended after its 1518-byte part: an adapter process was slow to exit.
    run_stage real-chain-aes-64 real_chain aes_encrypt real-chain-aes-64 --sizes 64
    run_stage adapter-crash-new-id adapter_crash_new_id
    run_stage adapter-crash-new-core adapter_crash_new_core
    run_stage matched-crash matched_crash
    run_stage local-irq local_irq
    run_stage xpm-layout xpm_layout
    run_stage xpm-layout-rest xpm_layout_rest
    run_stage xpm-layout-sizes xpm_layout_sizes
    run_stage adapter-layout adapter_layout
    run_stage best-layouts best_layouts
    run_stage copy-layout copy_layout
    run_stage slow-nf-layout slow_nf_layout
    run_stage crash-polling crash_polling
    run_stage packing-counts packing_counts
    run_stage layout-session-2 layout_session_2
    run_stage layout-session-2-rest layout_session_2_rest
    run_stage classifier-layout classifier_layout
    run_stage capacity-by-cost capacity capacity-by-cost "${by_cost[@]}"
    run_stage capacity-by-size capacity capacity-by-size "${by_size[@]}"
fi
stage=all; note complete
