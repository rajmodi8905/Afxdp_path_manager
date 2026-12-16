#!/bin/bash
# P4 competing ONVM adapter: after P5 part C. TX zero-copy qualification, then main campaign (fixed PMD).
set -u
V=/var/lib/pr1-final; P4=/home/raj.modi/xpm-next/p4-onvm-native-adapter; XPM=/home/raj.modi/xpm-next/xpm-next-run
OUT=$XPM/bench/results/p4-adapter-run; S=$XPM/bench/results/p5-deployment/sequence.tsv
GEN=$XPM/bench/generator/capacitygen/build/bench_capacitygen; ENV=/home/raj.modi/Afxdp_path_manager/bench/results/zero-copy-manager-20261202/inputs/paired.env
export SUDO_UID=1005 SUDO_GID=1005 PYTHONDONTWRITEBYTECODE=1 GIT_CONFIG_COUNT=2 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0=$P4 GIT_CONFIG_KEY_1=safe.directory GIT_CONFIG_VALUE_1=$XPM
rec() { printf '%s\t%s\t%s\n' "$1" "$(TZ=Asia/Kolkata date +%FT%T)" "$2" >> $S; }
while systemctl is-active -q xpm-p5-seq4 || systemctl is-active -q xpm-p5-seq3; do sleep 60; done
mkdir -p $OUT; chown raj.modi: $OUT; cd $P4
STATE=$V/host-isolation.p4-$(date -u +%Y%m%dT%H%M%S).json
python3 -I $V/host_isolation.py apply --state $STATE --measure 1-31 --housekeeping 0 > $OUT/isolation.json || { rec p4-halt isolation; exit 1; }
trap 'exit 143' TERM INT; trap 'python3 -I $V/host_isolation.py restore --state $STATE > $OUT/isolation-restore.json 2>&1; chown -R raj.modi: $OUT' EXIT
python3 bench/review/adapter_campaign.py --output $OUT/txpath --generator $GEN --implementation-root $XPM \
  --baseline $P4/bench/.build/onvm_af_xdp --pmd fixed-txpath --paired-env $ENV --qualify-only > $OUT/txpath.log 2>&1
rc=$?; rec p4-txpath $rc; [ $rc -eq 0 ] || exit 1
python3 bench/review/adapter_campaign.py --output $OUT/main --generator $GEN --implementation-root $XPM \
  --baseline $P4/bench/.build/onvm_af_xdp --pmd fixed --paired-env $ENV > $OUT/main.log 2>&1
rec p4-main $?
