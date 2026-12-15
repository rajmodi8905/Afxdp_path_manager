#!/bin/bash
# Phase 5: the NF-death frame-recovery fix (branch e6-owner-reclaim, 43ab24b), as root in unit pr1-followups5.
# E6r trial t04 lost 32 frames when a SIGKILLed NF died holding a burst; the fix tags each packet with the NF
# that dequeued it and sweeps a dead NF's frames. Same host isolation as phase 4, then:
#   e6r2    the 20-trial NF-kill series of E6r on the fixed release build (same trials, generator, 10 ms series)
#   e6r2v   its 10 SIGKILL trials on the fixed validation build (frame-state checks on; the sweep refuses any
#           frame that is not DPDK_OWNED and logs it)
#   e2xpm2  XPM's ONVM chains (matched kind onvm, 8 cases) on the fixed build: regression check against e2xpm
#   e1z2    zero-copy O2A crossing NDR/PDR at 64 and 1024 B, e1z's harness and inputs with the fixed build's
#           manager and NFs: regression check against e1z
# Isolation is restored on exit. No step starts after the cut-off, well before the sudo grant ends (02:05 IST).
set -u
B=/home/raj.modi/Afxdp_path_manager/bench/.build
RES=/home/raj.modi/Afxdp_path_manager/bench/results
F=$RES/paper-followups-20261214
E=$B/pr1-experiments
NEW=$B/pr1-reclaimfix
VAL=$B/pr1-reclaimfix-val
MB=$B/pr1-matched-baselines/bench/.build/onvm_af_xdp
SDK=/tmp/afxdp-pr1-review/dpdk
GEN=$RES/review-full-20261203/01-loss-load/inputs/bench_capacitygen
V=/var/lib/pr1-final
PY=/usr/bin/python3
STATUS=$F/sequence.tsv
CUTOFF=$(date -d '2026-12-15 23:00 IST' +%s)
export PYTHONDONTWRITEBYTECODE=1
# This unit runs as root without SUDO_UID, so git refuses worktrees owned by raj.modi; trust exactly these,
# for this run only (no change to root's git config).
export GIT_CONFIG_COUNT=3 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0=$NEW \
  GIT_CONFIG_KEY_1=safe.directory GIT_CONFIG_VALUE_1=$VAL GIT_CONFIG_KEY_2=safe.directory GIT_CONFIG_VALUE_2=$E
mkdir -p $F/logs

halt() { printf 'HALT5\t%s\t-\t%s\n' "$(TZ=Asia/Kolkata date +%FT%T)" "$1" >> $STATUS; exit 1; }
for n in enp129s0f0np0 enp129s0f1np1 enp193s0f0np0 enp193s0f1np1; do
  ! ip -d link show $n | grep -q prog/xdp || halt leftover-xdp
done
for u in pr1-followups pr1-followups2 pr1-followups3 pr1-followups4; do
  case $(systemctl show -p ActiveState --value $u 2>/dev/null) in active|activating|deactivating) halt "$u-active";; esac
done
h=$(git -C $NEW rev-parse HEAD) && [ -n "$h" ] && [ "$h" = "$(git -C $VAL rev-parse HEAD)" ] || halt builds-differ
for w in $NEW $VAL; do [ "$(readlink $w/bench/results)" = $RES ] || halt "no-results-link-$w"; done
$PY -I -c "import json,sys; d=json.load(open('$V/host-isolation.json')); sys.exit(0 if d.get('restored') else 1)" || halt isolation-not-restored
mv -n $V/host-isolation.json $V/host-isolation.fu4-$(date -u +%Y%m%dT%H%M%SZ).json
$PY -I $V/host_isolation.py apply --state $V/host-isolation.json --measure 1-31 --housekeeping 0 > $F/logs/isolation5.json
trap 'exit 143' TERM INT
trap '$PY -I $V/host_isolation.py restore --state $V/host-isolation.json > $F/logs/isolation5-restore.json 2>&1; chown -R raj.modi: $F' EXIT

irq_cont() { for p in $(pgrep -x irqbalance); do grep -q '^State:.*T' /proc/$p/status && kill -CONT $p; done; }
record() { printf '%s\t%s\t%s\t%s\n' $1 $2 "$(TZ=Asia/Kolkata date +%FT%T)" $3 >> $STATUS; }
in_time() { [ "$(date +%s)" -lt "$CUTOFF" ] || { record $1 "$(TZ=Asia/Kolkata date +%FT%T)" skipped-cutoff; return 1; }; }
quarantine() {
  $PY -I -c "import sys, json; from pathlib import Path; sys.path.insert(0, '$E/bench/review');
from paper_final import quarantine_unrecorded; print(json.dumps(quarantine_unrecorded(Path('$1'))))"
}

e6r2() {
  local start
  in_time e6r2 || return
  start=$(TZ=Asia/Kolkata date +%FT%T)
  bash $V/nfkill-e6r2.sh > $F/logs/e6r2.log 2>&1
  record e6r2 $start $?
  irq_cont
}

e6r2v() {
  local start
  in_time e6r2v || return
  start=$(TZ=Asia/Kolkata date +%FT%T)
  OUT=$F/e6r2v-nfkill SUBSET=KILL R=$VAL bash $V/nfkill-e6r2.sh > $F/logs/e6r2v.log 2>&1
  record e6r2v $start $?
  irq_cont
}

e2xpm2() {
  local start rc=1 try out=$F/e2-xpm-fixed
  start=$(TZ=Asia/Kolkata date +%FT%T)
  for try in 0 1 2; do
    in_time e2xpm2 || return
    [ -d $out/points ] && quarantine $out
    irq_cont
    $PY $NEW/bench/review/matched_baselines.py --output $out --generator $GEN --baseline $MB \
      --implementation-sdk $SDK --kinds onvm
    rc=$?
    [ $rc -eq 0 ] && break
    echo "== e2xpm2 attempt $try rc=$rc"
  done
  record e2xpm2 $start $rc
}

e1z2() {
  local start
  in_time e1z2 || return
  start=$(TZ=Asia/Kolkata date +%FT%T)
  irq_cont
  $PY $E/bench/review/ndrpdr.py --harness-root $E --implementation-root $NEW \
    --output $F/e1z2-zero-crossing --variants zero_copy_ipc_o2a --sizes 64 1024
  record e1z2 $start $?
  irq_cont
}

e6r2
e6r2v
e2xpm2 > $F/logs/e2xpm2.log 2>&1
e1z2 > $F/logs/e1z2.log 2>&1
irq_cont
echo "== $(TZ=Asia/Kolkata date +%T) phase 5 done"
