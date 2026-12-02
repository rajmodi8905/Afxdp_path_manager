#!/bin/bash
# Cross-chain IPC A/B: bidirectional A2O+O2A at saturation, kernel pktgen,
# zero-copy build vs copy-design baseline, interleaved, 3 runs per size.
set -u
log=~/zc_ipc_ab2.log
echo "start $(date -u +%FT%TZ)" >> $log
CC="AFXDP_CROSSCHAIN_MODE=bidir AFXDP_NATIVE_CHAIN=simple_forward,simple_forward AFXDP_MANAGER_CORE=23 AFXDP_NATIVE_NF_CORES=26,27 AFXDP_ONVM_NF_CORES=30,31 AFXDP_CORE_LIST=23-31 AFXDP_EAL_MASTER_CORE=24"
for size in 60 1020; do
  for rep in 1 2 3; do
    for build in zc base; do
      dir=~/zc_bench; [ $build = base ] && dir=~/zc_bench_base
      id=ipcab2-$build-$size-r$rep
      cd $dir
      for attempt in 1 2; do
        sudo -n rm -rf logs/stage-9/$id-capacity
        sudo -n env $CC AFXDP_CAPACITY_CONFIRM=YES RUN_ID=$id AFXDP_CAP_DURATION=20 AFXDP_CAP_PACKET_SIZES="$size" \
          timeout 600 scripts/run_combined_capacity_test.sh > /tmp/$id.out 2>&1
        rc=$?
        sudo -n ~/zc_impl/tests/zc_proof/hw_cleanup.sh > /dev/null 2>&1
        [ $rc -eq 0 ] && break
      done
      sudo -n chown -R raj.modi logs 2>/dev/null
      echo "$(date -u +%T) $build $size r$rep exit $rc attempt $attempt" >> $log
    done
  done
done
echo "done $(date -u +%FT%TZ)" >> $log
