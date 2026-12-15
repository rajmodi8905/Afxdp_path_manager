#!/bin/bash
# Root: uprobes on the stock ONVM manager's AF_XDP PMD RX/CQ paths during repro_onvm.sh; removes probes after.
set -u
T=/sys/kernel/tracing
BIN=/home/raj.modi/Afxdp_path_manager/bench/.build/pr1-matched-baselines/bench/.build/onvm_af_xdp/upstream/onvm/onvm_mgr/build/onvm_mgr
cleanup() { for e in rxret pullcq; do echo 0 > $T/events/pr1e2e/$e/enable 2>/dev/null; echo '!hist:keys=ret' > $T/events/pr1e2e/$e/trigger 2>/dev/null; echo '!hist:keys=common_pid' > $T/events/pr1e2e/$e/trigger 2>/dev/null; done
  for e in rxret pullcq; do echo "-:pr1e2e/$e" >> $T/uprobe_events 2>/dev/null; done; echo "probes left: $(grep -c pr1e2e $T/uprobe_events)"; }
trap cleanup EXIT
echo "r:pr1e2e/rxret $BIN:0x56af50 ret=%ax:u16" >> $T/uprobe_events
echo "p:pr1e2e/pullcq $BIN:0x56a6c0" >> $T/uprobe_events
echo 'hist:keys=ret:sort=hitcount.descending' > $T/events/pr1e2e/rxret/trigger
echo 'hist:keys=common_pid' > $T/events/pr1e2e/pullcq/trigger
echo 1 > $T/events/pr1e2e/rxret/enable; echo 1 > $T/events/pr1e2e/pullcq/enable
N=${N:-300000} RATE=${RATE:-100000} /home/raj.modi/pr1-e2e/dbg/repro_onvm.sh 2>&1 | grep -vE "^ +[0-9.]+%|^thread" 
echo "== rx return values"; grep -vE "^#|^$" $T/events/pr1e2e/rxret/hist | head -12
echo "== pull_umem_cq calls"; grep -vE "^#|^$" $T/events/pr1e2e/pullcq/hist | head -4
