#!/bin/bash
# P4 diagnosis (18 Dec): XPM with a redirect-only XDP program (campaigns/p4-adapter/diag/af_xdp_kern_min.c,
# like the DPDK PMD's default program: no packet read in the kernel), built in ~/xpm-next/xpm-minxdp.
# perf on CPU 23 at 5 Mpps (saturation) and 3.3 Mpps, 64 B.
set -u
V=/var/lib/pr1-final; XPM=/home/raj.modi/xpm-next/xpm-next-run; P4=/home/raj.modi/xpm-next/p4-onvm-native-adapter
S=$XPM/bench/results/p5-deployment/sequence.tsv; OUT=$P4/bench/results/p4-minxdp; XR=/home/raj.modi/xpm-next/xpm-minxdp
GEN=$XPM/bench/generator/capacitygen/build/bench_capacitygen; ENV0=/home/raj.modi/Afxdp_path_manager/bench/results/zero-copy-manager-20261202/inputs/paired.env
export SUDO_UID=1005 SUDO_GID=1005 PYTHONDONTWRITEBYTECODE=1 GIT_CONFIG_COUNT=3 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0=$P4 GIT_CONFIG_KEY_1=safe.directory GIT_CONFIG_VALUE_1=$XPM GIT_CONFIG_KEY_2=safe.directory GIT_CONFIG_VALUE_2=/home/raj.modi/xpm-next/xpm-minxdp
rec() { printf '%s\t%s\t%s\n' "$1" "$(TZ=Asia/Kolkata date +%FT%T)" "$2" >> $S; }
for n in enp129s0f0np0 enp129s0f1np1 enp193s0f0np0 enp193s0f1np1; do
  ! ip -d link show $n | grep -q prog/xdp || { rec halt profile-xdp-$n; exit 1; }
done
echo on > /sys/bus/usb/devices/usb3/power/control
ST=$V/host-isolation.p4minxdp-$(date -u +%Y%m%dT%H%M%S).json; CUR=
fin() { [ -n "$CUR" ] && python3 -I $V/host_isolation.py restore --state $CUR > $OUT.isolation-restore.json 2>&1; echo auto > /sys/bus/usb/devices/usb3/power/control; chown -R raj.modi: $OUT* 2>/dev/null; rec p4minxdp-end "usb3=$(cat /sys/bus/usb/devices/usb3/power/control)"; }
trap 'exit 143' TERM INT; trap fin EXIT
mkdir -p $OUT; sync; echo 1 > /proc/sys/vm/drop_caches; echo 1 > /proc/sys/vm/compact_memory
python3 -I $V/host_isolation.py apply --state $ST --measure 1-31 --housekeeping 0 > $OUT.isolation.json && CUR=$ST || { rec halt p4prof-isolation; exit 1; }
cd $P4
for r in 5000000 3300000; do
  python3 bench/review/adapter_profile.py --output $OUT/main-$r --generator $GEN --implementation-root $XR \
    --baseline $P4/bench/.build/onvm_af_xdp --pmd fixed --paired-env $ENV0 --systems xpm-o2a \
    --rate $r --size 64 --duration 30 >> $OUT/main.log 2>&1; rec p4minxdp-$r $?
done
