#!/bin/bash
# Root: kprobe xp_alloc_batch (fill-queue invalid/empty counters, pool geometry) during a repro. MODE=onvm|testpmd
set -u
T=/sys/kernel/tracing; I=$T/instances/pr1e2e
cleanup() { [ -d $I ] && { echo 0 > $I/tracing_on; echo 0 > $I/events/pr1e2e/xpa/enable 2>/dev/null; rmdir $I; }
  echo "-:pr1e2e/xpa" >> $T/kprobe_events 2>/dev/null; echo "probes left: $(grep -c pr1e2e $T/kprobe_events)"; }
trap cleanup EXIT
echo "p:pr1e2e/xpa xp_alloc_batch cnt=pool->dma_pages_cnt:u32 d0=+0(pool->dma_pages):x64 d1=+8(pool->dma_pages):x64 d2=+16(pool->dma_pages):x64 d3=+24(pool->dma_pages):x64 d4=+32(pool->dma_pages):x64 d5=+40(pool->dma_pages):x64 fqinv=pool->fq->invalid_descs:u64" >> $T/kprobe_events
mkdir -p $I; echo 16384 > $I/buffer_size_kb; echo 1 > $I/events/pr1e2e/xpa/enable; echo 1 > $I/tracing_on
if [ "${MODE:-onvm}" = onvm ]; then N=50000 RATE=100000 /home/raj.modi/pr1-e2e/dbg/repro_onvm.sh 2>&1 | grep -E "^\{|restored"
else N=50000 RATE=100000 EXTRA="--rxd=8192 --txd=8192" /home/raj.modi/pr1-e2e/dbg/repro.sh 2>&1 | grep -E "^\{|restored"; fi
echo 0 > $I/tracing_on; cat $I/trace | grep xpa > /tmp/pr1dbg-xpc.txt
echo "xp_alloc_batch calls: $(wc -l < /tmp/pr1dbg-xpc.txt)"; head -2 /tmp/pr1dbg-xpc.txt | cut -c40-250; echo ...; tail -2 /tmp/pr1dbg-xpc.txt | cut -c40-250
