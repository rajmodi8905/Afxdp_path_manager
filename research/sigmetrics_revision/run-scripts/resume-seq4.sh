#!/bin/bash
# resume-seq4 (18 Dec 16:30 IST): rerun of resume-seq3 after the port-1 need_wakeup fix (c9ca55f3).
# Stop the P4 step cleanly with: touch $OUT4/STOP (the retry loop then exits).
# resume-seq3 (18 Dec, after the second freeze): no E3 split-IRQ and no E4 tcp-queue runs
# (both froze amma). 1) P4 XPM-only with AF_XDP need_wakeup on (AFXDP_NEED_WAKEUP=1), against
# the unchanged adapter results; 2) E5 at 1518 B with the backlog-aware zero-copy audit.
set -u
V=/var/lib/pr1-final; XPM=/home/raj.modi/xpm-next/xpm-next-run; P4=/home/raj.modi/xpm-next/p4-onvm-native-adapter
R5=$XPM/bench/results/p5-deployment; S=$R5/sequence.tsv
OUT4=$P4/bench/results/p4-needwakeup2
GEN=$XPM/bench/generator/capacitygen/build/bench_capacitygen; ENV0=/home/raj.modi/Afxdp_path_manager/bench/results/zero-copy-manager-20261202/inputs/paired.env
export SUDO_UID=1005 SUDO_GID=1005 PYTHONDONTWRITEBYTECODE=1 GIT_CONFIG_COUNT=2 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0=$P4 GIT_CONFIG_KEY_1=safe.directory GIT_CONFIG_VALUE_1=$XPM
rec() { printf '%s\t%s\t%s\n' "$1" "$(TZ=Asia/Kolkata date +%FT%T)" "$2" >> $S; }
rec resume4-start "kernel=$(uname -r)"
for n in enp129s0f0np0 enp129s0f1np1 enp193s0f0np0 enp193s0f1np1; do
  ! ip -d link show $n | grep -q prog/xdp || { rec halt leftover-xdp-$n; exit 1; }
done
# What the reboot reset (pre-freeze values): node-3 hugepages 1024, /run/dpdk, one channel per test port,
# usb3 runtime PM on (user-approved 17 Dec: the empty hub's suspend loop pinned CPU 8).
h3=/sys/devices/system/node/node3/hugepages/hugepages-2048kB/nr_hugepages
[ "$(cat $h3)" -ge 1024 ] || echo 1024 > $h3; rec hugepages-node3 "$(cat $h3)"
install -d -m 0755 /run/dpdk
for n in enp129s0f0np0 enp129s0f1np1 enp193s0f0np0 enp193s0f1np1; do
  [ "$(ethtool -l $n | awk '/Current/{f=1} f&&/Combined/{print $2; exit}')" = 1 ] || ethtool -L $n combined 1
done; rec channels "$(for n in enp129s0f0np0 enp129s0f1np1 enp193s0f0np0 enp193s0f1np1; do ethtool -l $n | awk '/Current/{f=1} f&&/Combined/{printf "%s ", $2; exit}'; done)"
echo on > /sys/bus/usb/devices/usb3/power/control; rec usb3 "$(cat /sys/bus/usb/devices/usb3/power/control)"
prep() { sync; echo 1 > /proc/sys/vm/drop_caches; echo 1 > /proc/sys/vm/compact_memory; }
iso() { CUR=$1; python3 -I $V/host_isolation.py apply --state $1 --measure 1-31 --housekeeping 0; }
unis() { python3 -I $V/host_isolation.py restore --state $1; local r=$?; CUR=; return $r; }
CUR=
fin() { [ -n "$CUR" ] && unis $CUR > $R5/isolation-restore-halt4.json 2>&1; chown -R raj.modi: $R5 $OUT4 2>/dev/null; }
trap 'exit 143' TERM INT; trap fin EXIT
logof() { python3 -I -c "import sys,pathlib;print(pathlib.Path(sys.argv[1]).with_suffix('.log'))" "$1"; }
# ---- 1) P4, XPM only, need_wakeup on.
mkdir -p $OUT4/inputs; chown raj.modi: $OUT4
ENV1=$OUT4/inputs/paired-needwakeup.env; { cat $ENV0; echo 'BENCH_NEED_WAKEUP=1'; } > $ENV1
prep; ST=$V/host-isolation.p4nw2-$(date -u +%Y%m%dT%H%M%S).json
if iso $ST > $OUT4/isolation.json; then
  ( cd $P4
    for attempt in 1 2 3 4 5 6 7 8; do
      [ -e $OUT4/STOP ] && { rc=stopped; break; }
      cur=$(python3 -I -c "import json,sys;d=json.load(open(sys.argv[1]));c=d.get('current') or {};print(c.get('directory',''))" $OUT4/main/campaign-status.json 2>/dev/null || true)
      d=; [ -n "$cur" ] && d=$OUT4/main/$cur
      if [ -n "$d" ] && [ -e "$d" ] && [ ! -e "$d/measurement-summary.json" ]; then
        l=$(logof "$d"); if [ -e "$l" ] && grep -q "did not stop gracefully" "$l"; then
          mkdir -p $OUT4/aside; mv "$d" "$OUT4/aside/$(basename $d)-slowstop-$attempt"; mv "$l" "$OUT4/aside/$(basename $d)-slowstop-$attempt.log"; rec p4nw2-retry "$attempt $(basename $d)"
        elif [ $attempt -gt 1 ]; then rec p4nw2-other-failure "$(basename $d)"; break; fi
      fi
      python3 bench/review/adapter_campaign.py --output $OUT4/main --generator $GEN --implementation-root $XPM \
        --baseline $P4/bench/.build/onvm_af_xdp --pmd fixed --paired-env $ENV1 --systems xpm-o2a >> $OUT4/main.log 2>&1; rc=$?
      [ $rc -eq 0 ] && break
    done; rec p4nw2-main $rc )
  unis $ST > $OUT4/isolation-restore.json 2>&1
else rec p4nw2-halt isolation; fi
chown -R raj.modi: $OUT4
cd $XPM
# ---- 2) E5 at 1518 B (fresh; backlog-aware audit, 10 kpps qualification).
[ -e $R5/e5-1518 ] && { rec halt e5-1518-exists; exit 1; }
for n in enp129s0f0np0 enp129s0f1np1 enp193s0f0np0 enp193s0f1np1; do
  ! ip -d link show $n | grep -q prog/xdp || { rec halt e5-preflight-xdp-$n; exit 1; }
done
prep; ST=$V/host-isolation.e5r4-$(date -u +%Y%m%dT%H%M%S).json
if iso $ST > $R5/isolation-e5d.json; then
  python3 bench/review/ndrpdr.py --harness-root $XPM --implementation-root $XPM --output $R5/e5-1518 --qualification-rate 10000 \
    --variants e5_throughput_o2a --sizes 1518 --generator-binary $GEN >> $R5/e5-1518.log 2>&1; rec e5-1518 $?
  unis $ST > $R5/isolation-restore-e5d.json 2>&1
else rec e5-halt isolation; fi
for n in enp129s0f0np0 enp129s0f1np1 enp193s0f0np0 enp193s0f1np1; do ip -d link show $n | grep -q prog/xdp && rec leftover-xdp $n; done
echo auto > /sys/bus/usb/devices/usb3/power/control; rec usb3-restored "$(cat /sys/bus/usb/devices/usb3/power/control)"
rec resume4-done 0
