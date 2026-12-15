#!/bin/bash
# Sanity points on the final build (033c600) before the full campaign; isolated host.
set -u
V=/var/lib/pr1-final
OUT=/home/raj.modi/Afxdp_path_manager/bench/results/paper-final-smoke-20261212/final-check
STATE=$V/host-isolation.finalcheck-$(date -u +%H%M%S).json
mkdir -p $OUT
python3 -I $V/host_isolation.py apply --state $STATE --measure 1-31 --housekeeping 0 || exit 1
trap 'python3 -I $V/host_isolation.py restore --state $STATE; chown -R raj.modi: $OUT' EXIT
run() { $V/smoke.sh final-check/$1 $2 64 $3 30 $4 > $OUT/$1.log 2>&1; echo "$1 rc=$?" >> $OUT/runs.txt
  for p in $(pgrep -x irqbalance); do grep -q '^State:.*T' /proc/$p/status && kill -CONT $p; done; true; }
run o2a-3200000-final-r1 zero_copy_ipc_o2a 3200000 paired.env
run onvm-4000000-final-r1 combined_manager_onvm_only 4000000 standalone.env
run native-4500000-final-r1 combined_manager_native_only 4500000 standalone.env
