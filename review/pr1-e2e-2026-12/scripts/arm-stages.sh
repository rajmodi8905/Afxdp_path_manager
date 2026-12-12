#!/bin/bash
# Arm: stage-2 tail sequencer, then Harsh's stage-3 and stage-4 drivers (handover commands, verbatim args).
set -e
ROOT=/home/raj.modi/Afxdp_path_manager
BASE=$ROOT/bench/results/review-full-20261203
LOCK=$ROOT/bench/results/.paper-hardware.lock
PROF=$ROOT/bench/.build/pr1-copy-profiling
MATCHED=$ROOT/bench/.build/pr1-matched-baselines
ANALYSIS_PY=$ROOT/bench/.build/review-analysis-venv/bin/python
SDK=/tmp/afxdp-pr1-review/dpdk
L=/home/raj.modi/pr1-e2e
sudo -n install -m 0500 -o root -g root $L/stage2_tail.py /var/lib/pr1-e2e/stage2_tail.py
cd $ROOT
nohup sudo -n taskset -c 0 /usr/bin/python3 -I /var/lib/pr1-e2e/stage2_tail.py > $L/stage2-tail.log 2>&1 < /dev/null &
echo "stage2 tail pid $!"
nohup sudo -n taskset -c 0 python3 "$PROF/bench/review/continue_profiles.py" \
  --base "$BASE" --hardware-lock "$LOCK" --analysis-python "$ANALYSIS_PY" \
  --copy-root /home/raj.modi/zc_bench_base --zero-root /tmp/afxdp-pr1-review \
  --git-sha 3d63b6f1ebd159dbf3b57705be14664d43766181 > $L/stage3-driver.log 2>&1 < /dev/null &
echo "stage3 driver pid $!"
nohup sudo -n taskset -c 0 python3 "$MATCHED/bench/review/continue_matched_baselines.py" \
  --base "$BASE" --hardware-lock "$LOCK" --analysis-python "$ANALYSIS_PY" \
  --sdk "$SDK" --baseline "$MATCHED/bench/.build/onvm_af_xdp" \
  --build-user raj.modi --git-sha 14a2f9773d1344c79f7ad85669c39108f7e89390 > $L/stage4-driver.log 2>&1 < /dev/null &
echo "stage4 driver pid $!"
