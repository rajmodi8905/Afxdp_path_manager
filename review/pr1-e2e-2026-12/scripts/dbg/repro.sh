#!/bin/bash
# Root: testpmd on the AF_XDP vdev for DUT port1, macswap, with a raw-socket sender. Restores state.
set -u
DUT=enp129s0f1np1; GEN=enp193s0f1np1; DMAC=08:c0:eb:bf:ef:cb
N=${N:-300000}; RATE=${RATE:-100000}; FLOWS=${FLOWS:-1}; EXTRA=${EXTRA:-}
T=$(ls -d /home/raj.modi/Afxdp_path_manager/bench/.build/pr1-matched-baselines/bench/.build/onvm_af_xdp/upstream/dpdk/x86_64-afxdp-onvm-linuxapp-gcc)/app/testpmd
HP=/sys/devices/system/node/node3/hugepages/hugepages-2048kB/nr_hugepages
ch0=$(ethtool -l $DUT | awk '/Current/{c=1} c&&/Combined/{print $2; exit}'); hp0=$(cat $HP)
restore() { pkill -INT -f "file-prefix=pr1dbg" 2>/dev/null; sleep 2; pkill -KILL -f "file-prefix=pr1dbg" 2>/dev/null
  ip link set dev $DUT xdp off 2>/dev/null; ethtool -L $DUT combined $ch0; echo $hp0 > $HP; rm -rf /var/run/dpdk/pr1dbg; for m in $(mount -t hugetlbfs | cut -d" " -f3); do find $m -maxdepth 1 -name "pr1dbg*" -delete; done; echo $hp0 > $HP
  echo "restored: combined=$(ethtool -l $DUT | awk '/Current/{c=1} c&&/Combined/{print $2; exit}') hp=$(cat $HP) xdp=$(ip -d link show $DUT | grep -c 'prog/xdp')"; }
trap restore EXIT
ethtool -L $DUT combined 1; echo 1024 > $HP
ethtool -S $DUT > /tmp/pr1dbg-before.txt
timeout 40 $T -l 26,27 -n 4 --file-prefix=pr1dbg --no-pci --socket-mem 0,0,0,1024 \
   --vdev=net_af_xdp0,iface=$DUT,start_queue=0,queue_count=1 -- \
   --forward-mode=macswap --auto-start --stats-period 3 --nb-cores=1 $EXTRA > /tmp/pr1dbg-testpmd.log 2>&1 &
sleep 8
python3 -I /home/raj.modi/pr1-e2e/dbg/send.py $GEN $DMAC $N $RATE $FLOWS
sleep 4
ethtool -S $DUT > /tmp/pr1dbg-after.txt
python3 -I - <<'PY'
import re
r = lambda f: {k: int(v) for k, v in re.findall(r'^\s*(\S+): (\d+)$', open(f).read(), re.M)}
a, b = r('/tmp/pr1dbg-after.txt'), r('/tmp/pr1dbg-before.txt')
print({k: a[k]-b.get(k, 0) for k in sorted(a) if a[k]-b.get(k, 0) and any(t in k for t in ('rx0_', 'tx0_', 'out_of_buffer', 'rx_packets_phy', 'xsk'))})
PY
grep -E "RX-packets|TX-packets|RX-missed|RX-errors|Error|error|fail|Fail|zero|copy" /tmp/pr1dbg-testpmd.log | tail -14
