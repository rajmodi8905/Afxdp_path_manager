#!/bin/bash
set -u
V=/var/lib/pr1-final
OUT=/home/raj.modi/Afxdp_path_manager/bench/results/paper-final-smoke-20261212/profiles
for r in "pre2-kni kni_physical_recirculation 64 200000 paired.env" "pre2-l2fwd dpdk_l2fwd 64 5000000 standalone.env" "pre2-xdptx xdp_tx 64 5000000 $V/xdp.env"; do
  set -- $r
  $V/smoke.sh profiles/$1 $2 $3 $4 10 $5 > $OUT/$1.log 2>&1; echo "$1 rc=$?" >> $OUT/runs.txt
  for p in $(pgrep -x irqbalance); do grep -q '^State:.*T' /proc/$p/status && kill -CONT $p; done
done
lsmod | grep -c rte_kni >> $OUT/runs.txt
chown -R raj.modi: $OUT
