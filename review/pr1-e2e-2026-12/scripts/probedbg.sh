#!/bin/bash
# Root. Count hits on candidate mlx5 XSK TX functions over 3 s mid-point.
T=/sys/kernel/tracing; I=$T/instances/pr1e2e
fns="mlx5e_xsk_tx mlx5e_xmit_xdp_frame_mpwqe mlx5e_xmit_xdp_frame mlx5e_xsk_wakeup mlx5e_poll_xdpsq_cq"
cleanup() { echo 0 > $I/events/pr1e2e/enable 2>/dev/null; rmdir $I 2>/dev/null; for f in $fns; do echo "-:pr1e2e/$f" >> $T/kprobe_events 2>/dev/null; done; }
trap cleanup EXIT
GEN=bench_capacity; GEN=${GEN}g
for i in $(seq 1 240); do pgrep -x "$GEN" >/dev/null && break; sleep 0.5; done
sleep 7
: > $T/error_log
for f in $fns; do echo "p:pr1e2e/$f mlx5_core:$f" >> $T/kprobe_events || echo "define failed $f"; done
grep pr1e2e $T/kprobe_events; cat $T/error_log
mkdir -p $I; echo 1 > $I/events/pr1e2e/enable; sleep 1; echo 0 > $I/events/pr1e2e/enable
grep -v '^#' $I/trace | awk '{for(i=1;i<=NF;i++) if($i ~ /^pr1e2e|:$/) print $i}' | grep -oE '[a-z_0-9]+:$' | sort | uniq -c
grep -v '^#' $I/trace | head -3
grep -oE "entries-written: [0-9/]+" $I/trace
