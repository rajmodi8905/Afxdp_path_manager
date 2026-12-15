#!/bin/bash
# usage: smoke-r.sh NAME VARIANT SIZE PPS DURATION PROFILE  (root, inside afxdpbench.slice)
# smoke-e.sh on the NF-death recovery build (branch e6-owner-reclaim); R may name another build (the validation build).
# GEN defaults to the experiments build's generator, the binary E6r used. Extra BENCH_* env passes through.
set -u
R=${R:-/home/raj.modi/Afxdp_path_manager/bench/.build/pr1-reclaimfix}
I=/home/raj.modi/Afxdp_path_manager/bench/results/zero-copy-manager-20261202/inputs
O=/home/raj.modi/Afxdp_path_manager/bench/results/paper-followups-20261214/$1
GEN=${GEN:-/home/raj.modi/Afxdp_path_manager/bench/.build/pr1-experiments/bench/generator/capacitygen/build/bench_capacitygen}
extra=(BENCH_FLASH_SINGLE_QUEUE_IRQ_CPU=31 AFXDP_BASELINE_DPDK_SDK=/home/raj.modi/Afxdp_path_manager/dpdk)
profile=$6; [ "${profile:0:1}" = / ] || profile=$I/$6
case $2 in zero_copy_ipc_o2a|kni_physical_recirculation) extra+=(BENCH_PAIRED_IRQ_CPU=23);; esac
case $2 in combined_manager_*|zero_copy_ipc_o2a) extra+=(BENCH_REQUIRE_ZERO_COPY_AUDIT=1);; esac
exec flock -n /home/raj.modi/Afxdp_path_manager/bench/results/.paper-hardware.lock \
  env BENCH_CAPACITY_MODE=1 BENCH_NATIVE_NFS=2 BENCH_IMPLEMENTATION_ROOT=$R \
  BENCH_MANAGER_BINARY=$R/onvm/onvm_mgr/build/onvm_mgr_combined BENCH_BPF_OBJECT=$R/onvm/onvm_mgr/afxdp/af_xdp_kern.o \
  BENCH_CAPACITY_GENERATOR=$GEN BENCH_CONFIG=$profile "${extra[@]}" \
  python3 $R/bench/paper/run_point.py --variant $2 --frame-size $3 --offered-pps $4 --duration $5 \
  --repetition 1 --load-label smoke --output $O
