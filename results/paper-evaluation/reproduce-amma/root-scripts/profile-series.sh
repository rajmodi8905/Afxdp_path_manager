#!/bin/bash
# Preflight of every baseline through this harness (10 s each), then where-the-time-goes profiles on the isolated host (root, transient unit). Each run: one 30 s
# point at an overload rate; 12 s after the generator starts, perf samples DUT CPUs 23-31 for 10 s.
set -u
V=/var/lib/pr1-final
OUT=/home/raj.modi/Afxdp_path_manager/bench/results/paper-final-smoke-20261212/profiles
mkdir -p $OUT
python3 -I $V/host_isolation.py apply --state $V/host-isolation.profiles.json --measure 1-31 --housekeeping 0 > $OUT/isolation.json || exit 1
trap 'python3 -I $V/host_isolation.py restore --state $V/host-isolation.profiles.json > $OUT/isolation-restore.json' EXIT
PRE=(
 "pre-flash flash_vanilla 64 1000000 standalone.env"
 "pre-kni kni_physical_recirculation 64 200000 paired.env"
 "pre-l2fwd dpdk_l2fwd 64 5000000 standalone.env"
 "pre-stockonvm upstream_open_netvm 64 5000000 standalone.env"
 "pre-o2a zero_copy_ipc_o2a 64 1500000 paired.env"
)
for r in "${PRE[@]}"; do
  set -- $r
  $V/smoke.sh profiles/$1 $2 $3 $4 10 $5 > $OUT/$1.log 2>&1; echo "$1 rc=$?" >> $OUT/runs.txt
  for p in $(pgrep -x irqbalance); do grep -q '^State:.*T' /proc/$p/status && kill -CONT $p; done
done
RUNS=(
 "onvm combined_manager_onvm_only 64 4500000 standalone.env"
 "native combined_manager_native_only 64 4500000 standalone.env"
 "o2a zero_copy_ipc_o2a 64 2500000 paired.env"
 "stockonvm upstream_open_netvm 64 9000000 standalone.env"
)
descendants() { ps -e -o pid=,ppid=,comm= | awk -v root=$1 '{p[$1]=$2; c[$1]=$3} END {for (x in p) {y=x; while (y in p && y!=root && y>1) y=p[y]; if (y==root) print x, c[x]}}'; }
for r in "${RUNS[@]}"; do
  set -- $r; name=$1 variant=$2 size=$3 pps=$4 prof=$5
  $V/smoke.sh profiles/$name $variant $size $pps 30 $prof > $OUT/$name.log 2>&1 &
  sp=$!
  for i in $(seq 1 600); do
    kill -0 $sp 2>/dev/null || break
    if descendants $sp | grep -q ' bench_capacityg'; then
      sleep 12
      perf record -a -C 23-31 -F 999 -g -o $OUT/$name.perf.data -- sleep 10 > $OUT/$name.perf.log 2>&1
      break
    fi
    sleep 0.5
  done
  wait $sp; echo "$name rc=$?" >> $OUT/runs.txt
  for p in $(pgrep -x irqbalance); do grep -q '^State:.*T' /proc/$p/status && kill -CONT $p; done
done
chown -R raj.modi: $OUT 2>/dev/null
