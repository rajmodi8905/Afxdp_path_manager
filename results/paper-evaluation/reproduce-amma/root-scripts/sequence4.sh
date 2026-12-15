#!/bin/bash
# Fourth follow-up phase (review of 14 Dec, second round), as root in unit pr1-followups4.
# Waits for phases 1-3 to stop, applies the same host isolation, then:
#   e2xpm  XPM's ONVM chains (matched kind onvm) on the experiments build, so that XPM, the fixed
#          PMD (e2r) and the unfixed PMD (e2old) are measured in one follow-up period with one
#          generator and one isolation setup
#   e1c    copy vs zero-copy O2A crossing at one shared sustainable load (1.2 Mpps), 64 and 1024 B,
#          five 30 s runs per mode, modes alternating; same build, binaries and config, only
#          BENCH_CROSSING_COPY differs; each run records cycles, cache misses, loss and RTT;
#          the r3 generator binary, as in E1/E1z
#   e6r    the NF-kill series again, keeping the signal times and with a 10 ms receive series
# Isolation is restored on exit. No step starts after the cut-off, so nothing runs as root
# near the end of the sudo grant.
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
START_BY=$(date -d '2026-12-15 16:00 IST' +%s)
CUTOFF=$(date -d '2026-12-15 21:00 IST' +%s)
export PYTHONDONTWRITEBYTECODE=1

busy() {
  local u s
  for u in pr1-followups pr1-followups2 pr1-followups3; do
    s=$(systemctl show -p ActiveState --value $u 2>/dev/null)
    case $s in active|activating|deactivating|reloading) return 0 ;; esac
  done
  return 1
}
while busy; do
  [ "$(date +%s)" -lt "$START_BY" ] || { echo "earlier phases still running at deadline; nothing done"; exit 0; }
  sleep 60
done
sleep 60

halt() { printf 'HALT4\t%s\t-\t%s\n' "$(TZ=Asia/Kolkata date +%FT%T)" "$1" >> $STATUS; exit 1; }
for n in enp129s0f0np0 enp129s0f1np1 enp193s0f0np0 enp193s0f1np1; do
  ! ip -d link show $n | grep -q prog/xdp || halt leftover-xdp
done
$PY -I -c "import json,sys; d=json.load(open('$V/host-isolation.json')); sys.exit(0 if d.get('restored') else 1)" || halt isolation-not-restored
mv -n $V/host-isolation.json $V/host-isolation.fu2-$(date -u +%Y%m%dT%H%M%SZ).json
$PY -I $V/host_isolation.py apply --state $V/host-isolation.json --measure 1-31 --housekeeping 0 > $F/logs/isolation4.json
trap 'exit 143' TERM INT
trap '$PY -I $V/host_isolation.py restore --state $V/host-isolation.json > $F/logs/isolation4-restore.json 2>&1; chown -R raj.modi: $F' EXIT

irq_cont() { for p in $(pgrep -x irqbalance); do grep -q '^State:.*T' /proc/$p/status && kill -CONT $p; done; }
record() { printf '%s\t%s\t%s\t%s\n' $1 $2 "$(TZ=Asia/Kolkata date +%FT%T)" $3 >> $STATUS; }
in_time() { [ "$(date +%s)" -lt "$CUTOFF" ] || { record $1 "$(TZ=Asia/Kolkata date +%FT%T)" skipped-cutoff; return 1; }; }
quarantine() {
  $PY -I -c "import sys, json; from pathlib import Path; sys.path.insert(0, '$E/bench/review');
from paper_final import quarantine_unrecorded; print(json.dumps(quarantine_unrecorded(Path('$1'))))"
}

e2xpm() {
  local start rc=1 try out=$F/e2-xpm
  start=$(TZ=Asia/Kolkata date +%FT%T)
  for try in 0 1 2; do
    in_time e2xpm || return
    [ -d $out/points ] && quarantine $out
    irq_cont
    $PY $E/bench/review/matched_baselines.py --output $out --generator $GEN --baseline $MB \
      --implementation-sdk $SDK --kinds onvm
    rc=$?
    [ $rc -eq 0 ] && break
    echo "== e2xpm attempt $try rc=$rc"
  done
  record e2xpm $start $rc
}

e1c() {
  local start rep size mode order failed=0 name
  start=$(TZ=Asia/Kolkata date +%FT%T)
  mkdir -p $F/e1c
  [ -e $F/e1c/series.tsv ] || printf 'name\tmode\tframe_size\trepetition\toffered_pps\trc\n' > $F/e1c/series.tsv
  for rep in 1 2 3 4 5; do
    for size in 64 1024; do
      if [ $((rep % 2)) -eq 1 ]; then order="zero copy"; else order="copy zero"; fi
      for mode in $order; do
        in_time e1c || return
        name=$mode-$size-r$rep
        [ -e $F/e1c/$name ] && continue
        irq_cont
        if [ $mode = copy ]; then
          GEN=$GEN BENCH_CROSSING_COPY=1 $V/smoke-e.sh e1c/$name zero_copy_ipc_o2a $size 1200000 30 paired.env > $F/e1c/$name.log 2>&1
        else
          GEN=$GEN $V/smoke-e.sh e1c/$name zero_copy_ipc_o2a $size 1200000 30 paired.env > $F/e1c/$name.log 2>&1
        fi
        rc=$?
        [ $rc -eq 0 ] || failed=$((failed + 1))
        printf '%s\t%s\t%s\t%s\t%s\t%s\n' $name $mode $size $rep 1200000 $rc >> $F/e1c/series.tsv
      done
    done
  done
  irq_cont
  record e1c $start $failed
}

e6r() {
  local start
  in_time e6r || return
  start=$(TZ=Asia/Kolkata date +%FT%T)
  bash $V/nfkill-e6r.sh > $F/logs/e6r.log 2>&1
  record e6r $start $?
}

e2xpm > $F/logs/e2xpm.log 2>&1
e1c > $F/logs/e1c.log 2>&1
e6r
irq_cont
echo "== $(TZ=Asia/Kolkata date +%T) phase 4 done"
