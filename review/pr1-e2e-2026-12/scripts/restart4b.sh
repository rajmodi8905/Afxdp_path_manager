#!/bin/bash
set -e
ROOT=/home/raj.modi/Afxdp_path_manager
BASE=$ROOT/bench/results/review-full-20261203
MATCHED=$ROOT/bench/.build/pr1-matched-baselines
L=/home/raj.modi/pr1-e2e
pgrep -f 'continue_matched_baselines[.]py|matched_baselines[.]py' && { echo "stage 4 already running"; exit 1; }
sudo -n mv "$BASE/04-matched-stock-kernel" "$BASE/04-matched-stock-kernel.stalled-pool-geometry-20261212T0500Z"
sudo -n cp -a "$BASE/matched-continuation-status.json" "$BASE/matched-continuation-status.stalled-pool-geometry-20261212T0500Z.json"
# Free clean page cache and compact NUMA 2/3 so the generator can get hugepages (approved earlier).
sudo -n sh -c 'sync; echo 1 > /proc/sys/vm/drop_caches; echo 1 > /sys/devices/system/node/node2/compact; echo 1 > /sys/devices/system/node/node3/compact'
grep -h "MemFree" /sys/devices/system/node/node{2,3}/meminfo
cd $ROOT
nohup sudo -n taskset -c 0 python3 "$MATCHED/bench/review/continue_matched_baselines.py" \
  --base "$BASE" --hardware-lock "$ROOT/bench/results/.paper-hardware.lock" \
  --analysis-python "$ROOT/bench/.build/review-analysis-venv/bin/python" \
  --sdk /tmp/afxdp-pr1-review/dpdk --baseline "$MATCHED/bench/.build/onvm_af_xdp" \
  --build-user raj.modi --git-sha 9eee95632af75e44caa20d1a487c79fca6ad149c >> $L/stage4-driver.log 2>&1 < /dev/null &
echo "stage4 driver pid $!"; date -u
