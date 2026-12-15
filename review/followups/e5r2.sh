#!/bin/bash
# E5 rerun (root, unit pr1-e5r2): real upstream ONVM NFs (payload_scan -> aes_encrypt) on the O2A
# crossing, correctness at 100 pps for 10 s. Same frozen experiments manager and zero-copy O2A
# settings as every other follow-up run: BENCH_ZERO_COPY_O2A=1 puts the EAL master on CPU 24
# (NUMA 3, where the hugepages are). The phase-3 attempt omitted it, so the master ran on CPU 23
# (NUMA 2, no hugepages) and DPDK could not allocate the chain's first ring.
set -u
R=/home/raj.modi/Afxdp_path_manager/bench/.build/pr1-experiments
RES=/home/raj.modi/Afxdp_path_manager/bench/results
F=$RES/paper-followups-20261214
for n in enp129s0f0np0 enp129s0f1np1 enp193s0f0np0 enp193s0f1np1; do
  ! ip -d link show $n | grep -q prog/xdp || { echo "leftover XDP on $n"; exit 1; }
done
start=$(TZ=Asia/Kolkata date +%FT%T)
( cd $R && LC_ALL=C BENCH_E5_REAL_NFS=1 BENCH_ZERO_COPY_O2A=1 \
    BENCH_MANAGER_BINARY=$R/onvm/onvm_mgr/build/onvm_mgr_combined \
    BENCH_BPF_OBJECT=$R/onvm/onvm_mgr/afxdp/af_xdp_kern.o \
    flock -n $RES/.paper-hardware.lock bench/manager/combined/run.sh \
    --output $F/e5-real-nfs-r2 --duration 10 --rate-pps 100 --warmup 0 ) > $F/logs/e5r2.log 2>&1
rc=$?
printf '%s\t%s\t%s\t%s\n' e5r2 $start "$(TZ=Asia/Kolkata date +%FT%T)" $rc >> $F/sequence.tsv
for p in $(pgrep -x irqbalance); do grep -q '^State:.*T' /proc/$p/status && kill -CONT $p; done
chown -R raj.modi: $F
echo "e5r2 rc=$rc"
