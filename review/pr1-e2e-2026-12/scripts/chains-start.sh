#!/bin/bash
# Resume Harsh's chain sweep exactly as docs/handover-2026-12-11.md says (no extra flock).
cd /home/raj.modi/Afxdp_path_manager
sudo -n /opt/pr1-e2e/sbin/pr1-e2e status | grep -E "job_running|foreign"
sudo -n /opt/pr1-e2e/sbin/pr1-e2e prepare-memory | tail -1 | cut -c1-100
nohup sudo -n taskset -c 0 python3 \
  bench/.build/pr1-full-evaluation/bench/review/chains.py \
  --output bench/results/review-full-20261203/02-chain-length \
  --generator bench/results/review-full-20261203/01-loss-load/inputs/bench_capacitygen \
  > /home/raj.modi/pr1-e2e/chains-resume-20261211.log 2>&1 < /dev/null &
echo "started pid $!"
