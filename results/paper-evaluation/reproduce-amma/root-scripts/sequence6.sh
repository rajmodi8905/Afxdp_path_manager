#!/bin/bash
# Phase 6: rerun e2xpm2 (XPM's ONVM chains on the frame-recovery build, matched kind onvm, 8 cases), the
# throughput regression check against e2xpm. In phase 5 (unit pr1-followups5b) all three attempts stopped at
# setup: matched_baselines.py checks the stock-ONVM checkout's revision with git, and root without SUDO_UID
# refused that raj.modi-owned checkout. Nothing was measured. This phase waits for phase 5 to end, then runs
# e2xpm2 alone under the same host isolation, trusting exactly the checkouts it reads, for this run only.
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
CUTOFF=$(date -d '2026-12-15 18:00 IST' +%s)
export PYTHONDONTWRITEBYTECODE=1
export GIT_CONFIG_COUNT=5 \
  GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0=$NEW \
  GIT_CONFIG_KEY_1=safe.directory GIT_CONFIG_VALUE_1=$E \
  GIT_CONFIG_KEY_2=safe.directory GIT_CONFIG_VALUE_2=$MB/upstream \
  GIT_CONFIG_KEY_3=safe.directory GIT_CONFIG_VALUE_3=$MB/upstream/dpdk \
  GIT_CONFIG_KEY_4=safe.directory GIT_CONFIG_VALUE_4=$B/pr1-matched-baselines
mkdir -p $F/logs
record() { printf '%s\t%s\t%s\t%s\n' $1 $2 "$(TZ=Asia/Kolkata date +%FT%T)" $3 >> $STATUS; }
halt() { printf 'HALT6\t%s\t-\t%s\n' "$(TZ=Asia/Kolkata date +%FT%T)" "$1" >> $STATUS; exit 1; }

while :; do
  case $(systemctl show -p ActiveState --value pr1-followups5b 2>/dev/null) in
    active|activating|deactivating) ;;
    *) break;;
  esac
  [ "$(date +%s)" -lt "$CUTOFF" ] || halt phase5-still-running-at-cutoff
  sleep 60
done
[ "$(date +%s)" -lt "$CUTOFF" ] || halt after-cutoff
for n in enp129s0f0np0 enp129s0f1np1 enp193s0f0np0 enp193s0f1np1; do
  ! ip -d link show $n | grep -q prog/xdp || halt leftover-xdp
done
for d in $NEW $MB/upstream $MB/upstream/dpdk; do git -C $d rev-parse HEAD > /dev/null || halt "git-refuses-$d"; done
$PY -I -c "import json,sys; d=json.load(open('$V/host-isolation.json')); sys.exit(0 if d.get('restored') else 1)" || halt isolation-not-restored
mv -n $V/host-isolation.json $V/host-isolation.fu5-$(date -u +%Y%m%dT%H%M%SZ).json
$PY -I $V/host_isolation.py apply --state $V/host-isolation.json --measure 1-31 --housekeeping 0 > $F/logs/isolation6.json
trap 'exit 143' TERM INT
trap '$PY -I $V/host_isolation.py restore --state $V/host-isolation.json > $F/logs/isolation6-restore.json 2>&1; chown -R raj.modi: $F' EXIT
irq_cont() { for p in $(pgrep -x irqbalance); do grep -q '^State:.*T' /proc/$p/status && kill -CONT $p; done; }
quarantine() {
  $PY -I -c "import sys, json; from pathlib import Path; sys.path.insert(0, '$E/bench/review');
from paper_final import quarantine_unrecorded; print(json.dumps(quarantine_unrecorded(Path('$1'))))"
}

start=$(TZ=Asia/Kolkata date +%FT%T) rc=1 out=$F/e2-xpm-fixed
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
echo "== $(TZ=Asia/Kolkata date +%T) phase 6 done"
