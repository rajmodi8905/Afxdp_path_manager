#!/bin/bash
# E6r2: the E6r series (same 20 trials, signal times kept, 10 ms receive series) on the NF-death recovery build.
# OUT names the series directory; SUBSET=KILL runs only the SIGKILL trials; R (passed through) selects the build.
# Each trial: 30 s at 1 Mpps, 64 B; 12 s after the generator starts (inside the 30 s measured window, after the 5 s warmup), signal ONE ONVM NF
# found among this trial's own descendant processes. Results: $OUT/series.tsv
set -u
OUT=${OUT:-/home/raj.modi/Afxdp_path_manager/bench/results/paper-followups-20261214/e6r2-nfkill}
SERIES=$(basename $OUT)
mkdir -p $OUT
TRIALS=(
 "t01 combined_manager_onvm_only TERM bridge"   "t02 combined_manager_onvm_only KILL bridge"
 "t03 zero_copy_ipc_o2a TERM bridge"            "t04 zero_copy_ipc_o2a KILL simple_forward"
 "t05 combined_manager_onvm_only TERM simple_forward" "t06 combined_manager_onvm_only KILL simple_forward"
 "t07 zero_copy_ipc_o2a KILL bridge"            "t08 zero_copy_ipc_o2a TERM simple_forward"
 "t09 combined_manager_onvm_only TERM bridge"   "t10 combined_manager_onvm_only KILL bridge"
 "t11 zero_copy_ipc_o2a TERM bridge"            "t12 zero_copy_ipc_o2a KILL simple_forward"
 "t13 combined_manager_onvm_only TERM simple_forward" "t14 combined_manager_onvm_only KILL simple_forward"
 "t15 zero_copy_ipc_o2a KILL bridge"            "t16 zero_copy_ipc_o2a TERM simple_forward"
 "t17 combined_manager_onvm_only TERM bridge"   "t18 combined_manager_onvm_only KILL bridge"
 "t19 zero_copy_ipc_o2a TERM bridge"            "t20 zero_copy_ipc_o2a KILL simple_forward"
)
descendants() { ps -e -o pid=,ppid=,comm= | awk -v root=$1 '{p[$1]=$2; c[$1]=$3} END {for (x in p) {y=x; while (y in p && y!=root && y>1) y=p[y]; if (y==root) print x, c[x]}}'; }
segv0=$(dmesg | grep -c 'onvm_mgr_combin.*segfault')
printf 'trial\tvariant\tsignal\tnf\tsignalled_at_s\tpoint_rc\tsegv_in_logs\tnew_dmesg_segv\trestart_lines\n' > $OUT/series.tsv
for t in "${TRIALS[@]}"; do
  set -- $t; name=$1 variant=$2 sig=$3 nf=$4
  [ "${SUBSET:-}" = KILL ] && [ $sig != KILL ] && continue
  prof=standalone.env; [ $variant = zero_copy_ipc_o2a ] && prof=paired.env
  t0=$(date +%s.%N)
  : > $OUT/$name.log
  BENCH_RX_SERIES=1 BENCH_RX_SERIES_INTERVAL_MS=10 /var/lib/pr1-final/smoke-r.sh $SERIES/$name $variant 64 1000000 30 $prof >> $OUT/$name.log 2>&1 &
  sp=$!
  at=none
  for i in $(seq 1 600); do
    kill -0 $sp 2>/dev/null || break
    if descendants $sp | grep -q ' bench_capacityg'; then
      sleep 12
      pid=$(descendants $sp | awk -v n=$nf '$2==n {print $1}' | sort -n | head -1)
      if [ -n "$pid" ]; then kns=$(date +%s%N); echo "## kill_realtime_ns=$kns pid=$pid SIG$sig" >> $OUT/$name.log; printf "{\"kill_realtime_ns\": %s, \"pid\": %s, \"signal\": \"%s\", \"nf\": \"%s\"}\n" $kns $pid $sig $nf > $OUT/$name.kill.json; kill -$sig $pid && at=$(echo "$(date +%s.%N) - $t0" | bc); fi
      echo "## signalled $nf pid=${pid:-none} SIG$sig at ${at}s" >> $OUT/$name.log
      break
    fi
    sleep 0.5
  done
  wait $sp; rc=$?
  d=$OUT/$name
  segl=$(grep -rIl 'Segmentation fault' $d $OUT/$name.log 2>/dev/null | wc -l)
  rst=$(grep -rIhiE 'restart|respawn|stopped nf|nf .*exit' $d 2>/dev/null | wc -l)
  segv=$(( $(dmesg | grep -c 'onvm_mgr_combin.*segfault') - segv0 ))
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' $name $variant $sig $nf $at $rc $segl $segv $rst >> $OUT/series.tsv
  # never leave irqbalance stopped between trials
  for p in $(pgrep -x irqbalance); do grep -q '^State:.*T' /proc/$p/status && kill -CONT $p; done
done
chown -R raj.modi: $OUT 2>/dev/null
echo done >> $OUT/series.tsv.done
