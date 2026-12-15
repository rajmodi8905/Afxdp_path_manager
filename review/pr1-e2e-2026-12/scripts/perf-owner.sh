#!/bin/bash
# Root loop: make stage-3 perf.data files root-owned (content untouched) so Harsh's root-run
# `perf report` accepts them. Exits once the stage-3 driver has been gone for 3 checks.
B=/home/raj.modi/Afxdp_path_manager/bench/results/review-full-20261203/03-copy-attribution
gone=0; sleep 5
while [ $gone -lt 3 ]; do
    find "$B/points" -name perf.data ! -user root -exec chown root:root {} + 2>/dev/null
    if pgrep -f 'continue_profiles[.]py' >/dev/null; then gone=0; else gone=$((gone+1)); fi
    sleep 15
done
echo "perf-owner exit $(date -u)"
