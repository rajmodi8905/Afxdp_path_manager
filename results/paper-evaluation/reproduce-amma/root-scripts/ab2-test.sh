#!/bin/bash
# A/B of manager builds on the isolated host: O2A (64 B) and ONVM-only (64 B), 30 s points.
set -u
V=/var/lib/pr1-final
B=/home/raj.modi/pr1-final/bin
R=/home/raj.modi/Afxdp_path_manager/bench/.build/pr1-paper-final
OUT=/home/raj.modi/Afxdp_path_manager/bench/results/paper-final-smoke-20261212/ab2
STATE=$V/host-isolation.ab2-$(date -u +%H%M%S).json
mkdir -p $OUT
python3 -I $V/host_isolation.py apply --state $STATE --measure 1-31 --housekeeping 0 || exit 1
trap 'python3 -I $V/host_isolation.py restore --state $STATE; chown -R raj.modi: $OUT' EXIT
declare -A BIN=([cur]=$R/onvm/onvm_mgr/build/onvm_mgr_combined [b16k]=$B/mgr-batch-r16384 [fscan]=$B/mgr-fullscan [idle]=$B/mgr-idledrain)
run() { # name variant rate profile build
  MGR=${BIN[$5]} $V/smoke.sh ab2/$1 $2 64 $3 30 $4 > $OUT/$1.log 2>&1
  echo "$1 $5 $2 $3 rc=$?" >> $OUT/runs.txt
  for p in $(pgrep -x irqbalance); do grep -q '^State:.*T' /proc/$p/status && kill -CONT $p; done
  true
}
for rep in 1 2; do
  for rate in 4000000 4500000; do
    for b in cur b16k fscan idle; do run onvm-$rate-$b-r$rep combined_manager_onvm_only $rate standalone.env $b; done
  done
  for rate in 2800000 3200000; do
    for b in cur b16k fscan idle; do run o2a-$rate-$b-r$rep zero_copy_ipc_o2a $rate paired.env $b; done
  done
done
