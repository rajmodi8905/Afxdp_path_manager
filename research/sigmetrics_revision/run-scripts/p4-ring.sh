#!/bin/bash
# P4 diagnosis (18 Dec): XPM with 2048-entry AF_XDP rings (PMD-like; default 8192), built in
# ~/xpm-next/xpm-ring2048 with EXTRA_CFLAGS. perf on CPU 23 at 2.7 Mpps, then a 3.3 Mpps point, 64 B.
set -u
V=/var/lib/pr1-final; XPM=/home/raj.modi/xpm-next/xpm-next-run; P4=/home/raj.modi/xpm-next/p4-onvm-native-adapter
S=$XPM/bench/results/p5-deployment/sequence.tsv; OUT=$P4/bench/results/p4-ring2048; XR=/home/raj.modi/xpm-next/xpm-ring2048
GEN=$XPM/bench/generator/capacitygen/build/bench_capacitygen; ENV0=/home/raj.modi/Afxdp_path_manager/bench/results/zero-copy-manager-20261202/inputs/paired.env
export SUDO_UID=1005 SUDO_GID=1005 PYTHONDONTWRITEBYTECODE=1 GIT_CONFIG_COUNT=3 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0=$P4 GIT_CONFIG_KEY_1=safe.directory GIT_CONFIG_VALUE_1=$XPM GIT_CONFIG_KEY_2=safe.directory GIT_CONFIG_VALUE_2=/home/raj.modi/xpm-next/xpm-ring2048
rec() { printf '%s\t%s\t%s\n' "$1" "$(TZ=Asia/Kolkata date +%FT%T)" "$2" >> $S; }
for n in enp129s0f0np0 enp129s0f1np1 enp193s0f0np0 enp193s0f1np1; do
  ! ip -d link show $n | grep -q prog/xdp || { rec halt profile-xdp-$n; exit 1; }
done
echo on > /sys/bus/usb/devices/usb3/power/control
ST=$V/host-isolation.p4ring-$(date -u +%Y%m%dT%H%M%S).json; CUR=
fin() { [ -n "$CUR" ] && python3 -I $V/host_isolation.py restore --state $CUR > $OUT.isolation-restore.json 2>&1; echo auto > /sys/bus/usb/devices/usb3/power/control; chown -R raj.modi: $OUT* 2>/dev/null; rec p4ring-end "usb3=$(cat /sys/bus/usb/devices/usb3/power/control)"; }
trap 'exit 143' TERM INT; trap fin EXIT
mkdir -p $OUT; sync; echo 1 > /proc/sys/vm/drop_caches; echo 1 > /proc/sys/vm/compact_memory
python3 -I $V/host_isolation.py apply --state $ST --measure 1-31 --housekeeping 0 > $OUT.isolation.json && CUR=$ST || { rec halt p4prof-isolation; exit 1; }
cd $P4
for r in 2700000 3300000; do
  python3 bench/review/adapter_profile.py --output $OUT/main-$r --generator $GEN --implementation-root $XR \
    --baseline $P4/bench/.build/onvm_af_xdp --pmd fixed --paired-env $ENV0 --systems xpm-o2a \
    --rate $r --size 64 --duration 30 >> $OUT/main.log 2>&1; rec p4ring-$r $?
done
