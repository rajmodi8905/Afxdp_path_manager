#!/bin/bash
# Root: ftrace instance (napi polls on the DUT, RX-thread poll syscalls, queue IRQs) during repro_onvm.sh.
set -u
I=/sys/kernel/tracing/instances/pr1e2e
cleanup() { [ -d $I ] && { echo 0 > $I/tracing_on; rmdir $I; }; echo "instance left: $([ -d $I ] && echo yes || echo no)"; }
trap cleanup EXIT
mkdir -p $I; echo 16384 > $I/buffer_size_kb
echo 'dev_name == "enp129s0f1np1"' > $I/events/napi/napi_poll/filter
echo 1 > $I/events/napi/napi_poll/enable
for e in sys_enter_poll sys_exit_poll sys_enter_ppoll sys_exit_ppoll; do echo 'comm ~ "lcore-slave-28"' > $I/events/syscalls/$e/filter; echo 1 > $I/events/syscalls/$e/enable; done
echo 1 > $I/events/irq/irq_handler_entry/enable
echo 'name ~ "mlx5_comp0@pci:0000:81:00.1"' > $I/events/irq/irq_handler_entry/filter
echo 1 > $I/tracing_on
N=${N:-300000} RATE=${RATE:-100000} /home/raj.modi/pr1-e2e/dbg/repro_onvm.sh 2>&1 | grep -E "^\{|restored"
echo 0 > $I/tracing_on
cat $I/trace > /tmp/pr1dbg-trace.txt
echo "napi polls: $(grep -c napi_poll /tmp/pr1dbg-trace.txt)  poll enter: $(grep -cE 'sys_(poll|ppoll)\(' /tmp/pr1dbg-trace.txt)  irqs: $(grep -c irq_handler_entry /tmp/pr1dbg-trace.txt)"
grep napi_poll /tmp/pr1dbg-trace.txt | awk '{for(i=1;i<=NF;i++) if($i ~ /^work/) print $(i+1)}' | sort -n | uniq -c | sort -rn | head -5
grep -E "napi_poll|sys_poll|sys_ppoll|irq_handler" /tmp/pr1dbg-trace.txt | awk '{$1=""; print}' | grep -n "" | sed -n '1,4p'
echo ...; grep -E "napi_poll|poll|irq_handler" /tmp/pr1dbg-trace.txt | tail -25 | cut -c1-170
