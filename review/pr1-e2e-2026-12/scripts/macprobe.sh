#!/bin/bash
# Root. Sample DMAC/SMAC of frames the DUT's mlx5 XSK TX path transmits, for 0.3 s.
# Private ftrace instance; kprobes removed on exit. Usage: macprobe.sh OUT
set -u
T=/sys/kernel/tracing; I=$T/instances/pr1e2e; OUT=$1
cleanup() {
    echo 0 > $I/events/pr1e2e/enable 2>/dev/null
    rmdir $I 2>/dev/null
    for e in mp sq; do echo "-:pr1e2e/$e" >> $T/kprobe_events 2>/dev/null; done
}
trap cleanup EXIT
GEN=bench_capacity; GEN=${GEN}g
for i in $(seq 1 240); do pgrep -x "$GEN" >/dev/null && break; sleep 0.5; done
sleep 8
# x86-64: arg1 (xdptxd) in %si; xdptxd->data at +8; DMAC = bytes 0..5, SMAC = 6..11
echo 'p:pr1e2e/mp mlx5_core:mlx5e_xmit_xdp_frame_mpwqe d=+0(+8(%si)):x64 s=+6(+8(%si)):x64 l=+16(%si):u32' >> $T/kprobe_events
echo 'p:pr1e2e/sq mlx5_core:mlx5e_xmit_xdp_frame d=+0(+8(%si)):x64 s=+6(+8(%si)):x64 l=+16(%si):u32' >> $T/kprobe_events
mkdir -p $I; echo 65536 > $I/buffer_size_kb
echo 1 > $I/events/pr1e2e/enable; sleep 0.3; echo 0 > $I/events/pr1e2e/enable
cat $I/trace > $OUT
