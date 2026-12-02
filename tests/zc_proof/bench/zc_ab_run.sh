#!/bin/bash
# A/B capacity run: zero-copy build (~/zc_bench) vs copy-design baseline
# (~/zc_bench_base), ONVM compatibility variant, published offered rates.
set -u
declare -A RATE=([64]=76177031 [128]=29149132 [512]=18084426 [1024]=11973180)
log=~/zc_ab_run.log
echo "start $(date -u +%FT%TZ)" >> $log
for size in 64 128 512 1024; do
  for rep in 1 2 3; do
    for build in zc base; do
      dir=~/zc_bench; [ $build = base ] && dir=~/zc_bench_base
      out=bench/results/zc-ab/$build-$size-r$rep
      cd $dir
      [ -f $out/point.json ] && { echo "skip $build $size r$rep" >> $log; continue; }
      sudo -n rm -rf $out
      sudo -n env BENCH_CAPACITY_MODE=1 BENCH_CONFIG=$dir/bench/published/capacity-2026-12-01/preparation/single-queue-limit.env \
        timeout 900 python3 bench/paper/run_point.py --variant combined_manager_onvm_only --frame-size $size \
        --offered-pps ${RATE[$size]} --duration 30 --repetition $rep --output $out > /tmp/ab-$build-$size-$rep.log 2>&1
      rc=$?
      sudo -n chown -R raj.modi bench/results 2>/dev/null
      sudo -n ~/zc_impl/tests/zc_proof/hw_cleanup.sh > /dev/null 2>&1
      echo "$(date -u +%T) $build $size r$rep exit $rc $(python3 -I -c "import json;p=json.load(open(\"$out/point.json\"));print(round(p[\"offered_mpps\"],3),round(p[\"rx_mpps\"],3),round(p[\"loss_pct\"],2),p[\"correctness_pass\"],p[\"generator_rate_pass\"],p[\"cleanup_verified\"])" 2>/dev/null)" >> $log
    done
  done
done
echo "done $(date -u +%FT%TZ)" >> $log
