#!/bin/bash
# Probe: does the adapter qualify with the plain fixed PMD (txpath build failed to init)?
set -u
V=/var/lib/pr1-final; P4=/home/raj.modi/xpm-next/p4-onvm-native-adapter; XPM=/home/raj.modi/xpm-next/xpm-next-run
OUT=$P4/bench/results/p4-probe; GEN=$XPM/bench/generator/capacitygen/build/bench_capacitygen
ENV=/home/raj.modi/Afxdp_path_manager/bench/results/zero-copy-manager-20261202/inputs/paired.env
export SUDO_UID=1005 SUDO_GID=1005 PYTHONDONTWRITEBYTECODE=1 GIT_CONFIG_COUNT=2 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0=$P4 GIT_CONFIG_KEY_1=safe.directory GIT_CONFIG_VALUE_1=$XPM
mkdir -p $OUT; cd $P4
python3 bench/review/adapter_campaign.py --output $OUT/fixed --generator $GEN --implementation-root $XPM \
  --baseline $P4/bench/.build/onvm_af_xdp --pmd fixed --paired-env $ENV --qualify-only > $OUT/fixed.log 2>&1
echo rc=$? >> $OUT/fixed.log; chown -R raj.modi: $OUT
