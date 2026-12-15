#!/bin/bash
# Second follow-up phase, as root in unit pr1-followups2. Waits for pr1-followups to finish,
# applies the same host isolation, then:
#   e2r    resume E2 (fixed AF_XDP PMD) after its stop at onvm-af-xdp/3/64 (a late collector
#          window, the harness's integrity check); the unrecorded attempt is moved aside, not deleted
#   e2old  the unfixed DPDK 20.05 AF_XDP PMD, same kinds/generator/isolation, so old and fixed
#          PMD are measured in the same follow-up period (review of 14 Dec)
# Each step gets up to two unattended resumptions, as paper_final.py does. Isolation is restored
# on exit. Gives up without touching the host if pr1-followups is still running at the deadline.
set -u
B=/home/raj.modi/Afxdp_path_manager/bench/.build
RES=/home/raj.modi/Afxdp_path_manager/bench/results
F=$RES/paper-followups-20261214
E=$B/pr1-experiments
MB=$B/pr1-matched-baselines/bench/.build/onvm_af_xdp
SDK=/tmp/afxdp-pr1-review/dpdk
GEN=$RES/review-full-20261203/01-loss-load/inputs/bench_capacitygen
V=/var/lib/pr1-final
PY=/usr/bin/python3
STATUS=$F/sequence.tsv
DEADLINE=$(date -d '2026-12-15 12:00 IST' +%s)
export PYTHONDONTWRITEBYTECODE=1

while systemctl is-active -q pr1-followups; do
  [ "$(date +%s)" -lt "$DEADLINE" ] || { echo "pr1-followups still running at deadline; nothing done"; exit 0; }
  sleep 60
done
sleep 30  # let pr1-followups' ExecStopPost restore isolation

for n in enp129s0f0np0 enp129s0f1np1 enp193s0f0np0 enp193s0f1np1; do
  ! ip -d link show $n | grep -q prog/xdp || { printf 'HALT2\t%s\t-\tleftover-xdp\n' "$(TZ=Asia/Kolkata date +%FT%T)" >> $STATUS; exit 1; }
done
$PY -I -c "import json,sys; d=json.load(open('$V/host-isolation.json')); sys.exit(0 if d.get('restored') else 1)" \
  || { printf 'HALT2\t%s\t-\tisolation-not-restored\n' "$(TZ=Asia/Kolkata date +%FT%T)" >> $STATUS; exit 1; }
mv -n $V/host-isolation.json $V/host-isolation.fu1-$(date -u +%Y%m%dT%H%M%SZ).json
$PY -I $V/host_isolation.py apply --state $V/host-isolation.json --measure 1-31 --housekeeping 0 > $F/logs/isolation2.json
trap '$PY -I $V/host_isolation.py restore --state $V/host-isolation.json > $F/logs/isolation2-restore.json 2>&1; chown -R raj.modi: $F' EXIT

quarantine() {  # same rule as paper_final.quarantine_unrecorded
  $PY -I -c "import sys, json; from pathlib import Path; sys.path.insert(0, '$E/bench/review');
from paper_final import quarantine_unrecorded; print(json.dumps(quarantine_unrecorded(Path('$1'))))"
}
matched() {  # $1 output dir; PMD selection comes from the environment
  $PY $E/bench/review/matched_baselines.py --output $1 --generator $GEN --baseline $MB \
    --implementation-sdk $SDK --kinds onvm-af-xdp
}
step() {  # $1 name, $2 output, $3 PMD selection ('' = stock)
  local start rc=1 try
  start=$(TZ=Asia/Kolkata date +%FT%T)
  for try in 0 1 2; do
    [ -d $2/points ] && quarantine $2
    for p in $(pgrep -x irqbalance); do grep -q '^State:.*T' /proc/$p/status && kill -CONT $p; done
    if [ -n "$3" ]; then BENCH_ONVM_AFXDP_PMD=$3 matched $2; else matched $2; fi
    rc=$?
    [ $rc -eq 0 ] && break
    echo "== $1 attempt $try rc=$rc"
  done
  printf '%s\t%s\t%s\t%s\n' $1 $start "$(TZ=Asia/Kolkata date +%FT%T)" $rc >> $STATUS
}

step e2r $F/e2-pmd-fixed fixed > $F/logs/e2r.log 2>&1
step e2old $F/e2-pmd-stock '' > $F/logs/e2old.log 2>&1
echo "== $(TZ=Asia/Kolkata date +%T) phase 2 done"
