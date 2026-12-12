#!/bin/bash
# Root: start the stock ONVM manager on the AF_XDP vdev, print its packet pool layout via dpdk-procinfo, restore.
set -u
DUT=enp129s0f1np1
B=/home/raj.modi/Afxdp_path_manager/bench/.build/pr1-matched-baselines
MGR=$B/bench/.build/onvm_af_xdp/upstream/onvm/onvm_mgr/build/onvm_mgr
PI=$B/bench/.build/onvm_af_xdp/upstream/dpdk/x86_64-afxdp-onvm-linuxapp-gcc/app/dpdk-procinfo
HP=/sys/devices/system/node/node3/hugepages/hugepages-2048kB/nr_hugepages
ch0=$(ethtool -l $DUT | awk '/Current/{c=1} c&&/Combined/{print $2; exit}'); hp0=$(cat $HP)
restore() { pkill -INT -f "file-prefix=pr1dbg" 2>/dev/null; sleep 3; pkill -KILL -f "file-prefix=pr1dbg" 2>/dev/null; sleep 1
  ip link set dev $DUT xdp off 2>/dev/null; ethtool -L $DUT combined $ch0; rm -rf /var/run/dpdk/pr1dbg
  for m in $(mount -t hugetlbfs | cut -d" " -f3); do find $m -maxdepth 1 -name "pr1dbg*" -delete; done; echo $hp0 > $HP
  echo "restored: combined=$(ethtool -l $DUT | awk '/Current/{c=1} c&&/Combined/{print $2; exit}') hp=$(cat $HP) xdp=$(ip -d link show $DUT | grep -c 'prog/xdp') procs=$(pgrep -fc file-prefix=pr1dbg)"; }
trap restore EXIT
ethtool -L $DUT combined 1; echo 1024 > $HP
$MGR -l 24,25,28 -n 4 --master-lcore 24 --no-pci --vdev=net_af_xdp0,iface=$DUT,start_queue=0,queue_count=1 \
  --proc-type=primary --file-prefix=pr1dbg --socket-mem=0,0,0,1024 --base-virtaddr=0x7f000000000 \
  -- -p 1 -n 0x4000000 -s stdout -z 1 -v 1 > /tmp/pr1dbg-mgr.log 2>&1 &
sleep 10
gdb -q -batch -p $(pgrep -f "onvm_mgr.*file-prefix=pr1dbg" | head -1) -x /home/raj.modi/pr1-e2e/dbg/pool.gdb 2>&1 | grep -E "^pool=|^chunk"
