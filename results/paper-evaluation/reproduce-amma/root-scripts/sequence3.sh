#!/bin/bash
# Third follow-up phase, as root in unit pr1-followups3: E5 (real upstream ONVM NFs, correctness
# at 100 pps for 10 s) after phases 1 and 2 have fully stopped. The phase-1 E5 step exited 64
# because run.sh's signature check used a bash range that the system locale (en_IN) breaks;
# LC_ALL=C gives the check its intended meaning without changing the experiments checkout
# (the fix itself is experiments-final 4bd6d20). No host isolation: a 100 pps correctness run
# does not need it, and not touching isolation avoids racing phase 2's restore.
set -u
B=/home/raj.modi/Afxdp_path_manager/bench/.build
RES=/home/raj.modi/Afxdp_path_manager/bench/results
F=$RES/paper-followups-20261214
E=$B/pr1-experiments
STATUS=$F/sequence.tsv
DEADLINE=$(date -d '2026-12-15 18:00 IST' +%s)
export PYTHONDONTWRITEBYTECODE=1

busy() {
  local u s
  for u in pr1-followups pr1-followups2; do
    s=$(systemctl show -p ActiveState --value $u 2>/dev/null)
    case $s in active|activating|deactivating|reloading) return 0 ;; esac
  done
  return 1
}
while busy; do
  [ "$(date +%s)" -lt "$DEADLINE" ] || { echo "earlier phases still running at deadline; nothing done"; exit 0; }
  sleep 60
done
sleep 60

for n in enp129s0f0np0 enp129s0f1np1 enp193s0f0np0 enp193s0f1np1; do
  ! ip -d link show $n | grep -q prog/xdp || { printf 'HALT3\t%s\t-\tleftover-xdp\n' "$(TZ=Asia/Kolkata date +%FT%T)" >> $STATUS; exit 1; }
done
for p in $(pgrep -x irqbalance); do grep -q '^State:.*T' /proc/$p/status && kill -CONT $p; done

start=$(TZ=Asia/Kolkata date +%FT%T)
( cd $E && LC_ALL=C BENCH_E5_REAL_NFS=1 flock -n $RES/.paper-hardware.lock bench/manager/combined/run.sh \
    --output $F/e5-real-nfs --duration 10 --rate-pps 100 --warmup 0 ) > $F/logs/e5r.log 2>&1
rc=$?
printf '%s\t%s\t%s\t%s\n' e5r $start "$(TZ=Asia/Kolkata date +%FT%T)" $rc >> $STATUS
for p in $(pgrep -x irqbalance); do grep -q '^State:.*T' /proc/$p/status && kill -CONT $p; done
chown -R raj.modi: $F
echo "== $(TZ=Asia/Kolkata date +%T) phase 3 done rc=$rc"
