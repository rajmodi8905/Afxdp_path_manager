#!/bin/bash
# Phase 7: rerun e2xpm2r (XPM's ONVM chains on the frame-recovery build, matched kind onvm, 8 cases), the
# throughput regression check against e2xpm. Phase 6's three attempts stopped at setup: root git refused the
# raj.modi-owned DPDK SDK checkout ($SDK), which phase 6 did not list as safe. Nothing was measured. This
# phase also trusts that checkout, for this run only, and checks every checkout git reads before starting.
set -u
B=/home/raj.modi/Afxdp_path_manager/bench/.build
RES=/home/raj.modi/Afxdp_path_manager/bench/results
F=$RES/paper-followups-20261214
E=$B/pr1-experiments
NEW=$B/pr1-reclaimfix
MB=$B/pr1-matched-baselines/bench/.build/onvm_af_xdp
SDK=/tmp/afxdp-pr1-review/dpdk
GEN=$RES/review-full-20261203/01-loss-load/inputs/bench_capacitygen
V=/var/lib/pr1-final
PY=/usr/bin/python3
STATUS=$F/sequence.tsv
CUTOFF=$(date -d '2026-12-15 23:00 IST' +%s)
export PYTHONDONTWRITEBYTECODE=1
export GIT_CONFIG_COUNT=6 \
  GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0=$NEW \
  GIT_CONFIG_KEY_1=safe.directory GIT_CONFIG_VALUE_1=$E \
  GIT_CONFIG_KEY_2=safe.directory GIT_CONFIG_VALUE_2=$MB/upstream \
  GIT_CONFIG_KEY_3=safe.directory GIT_CONFIG_VALUE_3=$MB/upstream/dpdk \
  GIT_CONFIG_KEY_4=safe.directory GIT_CONFIG_VALUE_4=$B/pr1-matched-baselines \
  GIT_CONFIG_KEY_5=safe.directory GIT_CONFIG_VALUE_5=$SDK
mkdir -p $F/logs
record() { printf '%s\t%s\t%s\t%s\n' $1 $2 "$(TZ=Asia/Kolkata date +%FT%T)" $3 >> $STATUS; }
halt() { printf 'HALT7\t%s\t-\t%s\n' "$(TZ=Asia/Kolkata date +%FT%T)" "$1" >> $STATUS; exit 1; }

[ "$(date +%s)" -lt "$CUTOFF" ] || halt after-cutoff
for n in enp129s0f0np0 enp129s0f1np1 enp193s0f0np0 enp193s0f1np1; do
  ! ip -d link show $n | grep -q prog/xdp || halt leftover-xdp
done
for d in $NEW $E $MB/upstream $MB/upstream/dpdk $SDK; do git -C $d rev-parse HEAD > /dev/null || halt "git-refuses-$d"; done
$PY -I -c "import json,sys; d=json.load(open('$V/host-isolation.json')); sys.exit(0 if d.get('restored') else 1)" || halt isolation-not-restored
mv -n $V/host-isolation.json $V/host-isolation.fu6-$(date -u +%Y%m%dT%H%M%SZ).json
$PY -I $V/host_isolation.py apply --state $V/host-isolation.json --measure 1-31 --housekeeping 0 > $F/logs/isolation7.json
trap 'exit 143' TERM INT
trap '$PY -I $V/host_isolation.py restore --state $V/host-isolation.json > $F/logs/isolation7-restore.json 2>&1; chown -R raj.modi: $F' EXIT
irq_cont() { for p in $(pgrep -x irqbalance); do grep -q '^State:.*T' /proc/$p/status && kill -CONT $p; done; }
quarantine() {
  $PY -I -c "import sys, json; from pathlib import Path; sys.path.insert(0, '$E/bench/review');
from paper_final import quarantine_unrecorded; print(json.dumps(quarantine_unrecorded(Path('$1'))))"
}

out=$F/e2-xpm-fixed
[ -e $out ] && { [ -d $out/points ] && halt e2-xpm-fixed-has-points; mv -n $out $out.setup-failed-1249 || halt cannot-move-old-output; }
start=$(TZ=Asia/Kolkata date +%FT%T) rc=1
for try in 0 1 2; do
  [ "$(date +%s)" -lt "$CUTOFF" ] || { record e2xpm2r "$start" skipped-cutoff; break; }
  [ -d $out/points ] && quarantine $out
  irq_cont
  $PY $NEW/bench/review/matched_baselines.py --output $out --generator $GEN --baseline $MB \
    --implementation-sdk $SDK --kinds onvm >> $F/logs/e2xpm2r.log 2>&1
  rc=$?
  [ $rc -eq 0 ] && break
  echo "== e2xpm2r attempt $try rc=$rc" >> $F/logs/e2xpm2r.log
done
record e2xpm2r "$start" $rc
irq_cont
echo "== $(TZ=Asia/Kolkata date +%T) phase 7 done"
