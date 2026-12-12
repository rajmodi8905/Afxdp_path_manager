#!/bin/bash
# Root: stock ONVM manager + amma l2fwd NF on the AF_XDP vdev (exact harness command lines), raw sender.
set -u
DUT=enp129s0f1np1; GEN=enp193s0f1np1; DMAC=08:c0:eb:bf:ef:cb
N=${N:-300000}; RATE=${RATE:-100000}; FLOWS=${FLOWS:-1}; IRQCPU=${IRQCPU:-}
B=/home/raj.modi/Afxdp_path_manager/bench/.build/pr1-matched-baselines
MGR=$B/bench/.build/onvm_af_xdp/upstream/onvm/onvm_mgr/build/onvm_mgr
NF=$B/bench/baselines/open_netvm/build/amma_onvm_l2fwd
HP=/sys/devices/system/node/node3/hugepages/hugepages-2048kB/nr_hugepages
L=/tmp/pr1dbg; rm -rf $L; mkdir -p $L
ch0=$(ethtool -l $DUT | awk '/Current/{c=1} c&&/Combined/{print $2; exit}'); hp0=$(cat $HP)
restore() { pkill -INT -f "file-prefix=pr1dbg" 2>/dev/null; sleep 3; pkill -KILL -f "file-prefix=pr1dbg" 2>/dev/null; sleep 1
  ip link set dev $DUT xdp off 2>/dev/null; ethtool -L $DUT combined $ch0; rm -rf /var/run/dpdk/pr1dbg
  for m in $(mount -t hugetlbfs | cut -d" " -f3); do find $m -maxdepth 1 -name "pr1dbg*" -delete; done; echo $hp0 > $HP
  [ -n "${irq_restore:-}" ] && echo "$irq_restore" > /proc/irq/$irq/smp_affinity_list
  echo "restored: combined=$(ethtool -l $DUT | awk '/Current/{c=1} c&&/Combined/{print $2; exit}') hp=$(cat $HP) xdp=$(ip -d link show $DUT | grep -c 'prog/xdp') procs=$(pgrep -fc file-prefix=pr1dbg)"; }
trap restore EXIT
ethtool -L $DUT combined 1; echo 1024 > $HP
if [ -n "$IRQCPU" ]; then
  irq=$(grep -E "mlx5_comp0@pci:0000:81:00.1" /proc/interrupts | awk -F: '{print $1}' | tr -d ' ' | head -1)
  irq_restore=$(cat /proc/irq/$irq/smp_affinity_list); echo $IRQCPU > /proc/irq/$irq/smp_affinity_list; echo "irq $irq -> $IRQCPU (was $irq_restore)"
fi
ethtool -S $DUT > $L/before.txt
$MGR -l 24,25,28 -n 4 --master-lcore 24 --no-pci --vdev=net_af_xdp0,iface=$DUT,start_queue=0,queue_count=1 \
  --proc-type=primary --file-prefix=pr1dbg --socket-mem=0,0,0,1024 --base-virtaddr=0x7f000000000 \
  -- -p 1 -n 0x4000000 -s stdout -z 1 -v 1 > $L/mgr.log 2>&1 &
sleep 10
$NF -l 26 -n 4 --no-pci --proc-type=secondary --file-prefix=pr1dbg --base-virtaddr=0x7f000000000 \
  -- -r 1 -n 1 -m -- --out-port 0 > $L/nf.log 2>&1 &
sleep 6
python3 -I /home/raj.modi/pr1-e2e/dbg/send.py $GEN $DMAC $N $RATE $FLOWS
sleep 4
ethtool -S $DUT > $L/after.txt
python3 -I - <<'PY'
import re
r = lambda f: {k: int(v) for k, v in re.findall(r'^\s*(\S+): (\d+)$', open(f).read(), re.M)}
a, b = r('/tmp/pr1dbg/after.txt'), r('/tmp/pr1dbg/before.txt')
print({k: a[k]-b.get(k, 0) for k in sorted(a) if a[k]-b.get(k, 0) and any(t in k for t in ('rx0_xsk', 'tx0_xsk', 'out_of_buffer', 'rx_packets_phy'))})
PY
mp=$(pgrep -f "onvm_mgr.*file-prefix=pr1dbg" | head -1)
for t in /proc/$mp/task/*; do echo "thread $(basename $t) $(cat $t/comm) cpu=$(awk '{print $39}' $t/stat) state=$(awk '{print $3}' $t/stat) wchan=$(cat $t/wchan) utime=$(awk '{print $14}' $t/stat)"; done
perf record -q -C 25,28 -o $L/perf.data -- sleep 2 2>/dev/null
perf report -i $L/perf.data --stdio --sort cpu,sym 2>/dev/null | grep -v "^#" | grep -v "^$" | head -14
grep -E "^[0-9]{4}-" $L/mgr.log | tail -2; grep -iE "error|fail|cannot|warn" $L/mgr.log | head -5
