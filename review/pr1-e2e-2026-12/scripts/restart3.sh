#!/bin/bash
set -e
ROOT=/home/raj.modi/Afxdp_path_manager
BASE=$ROOT/bench/results/review-full-20261203
L=/home/raj.modi/pr1-e2e
sudo -n install -m 0500 -o root -g root $L/perf-owner.sh /var/lib/pr1-e2e/perf-owner.sh
sudo -n find $BASE/03-copy-attribution/points -name perf.data ! -user root -exec chown root:root {} +
cd $ROOT
nohup sudo -n taskset -c 0 python3 "$ROOT/bench/.build/pr1-copy-profiling/bench/review/continue_profiles.py" \
  --base "$BASE" --hardware-lock "$ROOT/bench/results/.paper-hardware.lock" \
  --analysis-python "$ROOT/bench/.build/review-analysis-venv/bin/python" \
  --copy-root /home/raj.modi/zc_bench_base --zero-root /tmp/afxdp-pr1-review \
  --git-sha 3d63b6f1ebd159dbf3b57705be14664d43766181 >> $L/stage3-driver.log 2>&1 < /dev/null &
echo "stage3 driver pid $!"
nohup sudo -n /var/lib/pr1-e2e/perf-owner.sh > $L/perf-owner.log 2>&1 < /dev/null &
echo "perf-owner pid $!"
date -u
