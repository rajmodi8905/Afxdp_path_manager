#!/bin/bash
# Restore the DUT after a crashed manager run (the gates do not always clean
# up when the manager dies): stop stray manager/NF processes, detach XDP,
# unmount gate hugetlbfs mounts, drop stale DPDK runtime dirs. Needs root.
set -u
pkill -x onvm_mgr_combined 2>/dev/null
for p in simple_forward bridge; do pkill -f "examples/$p/build/$p" 2>/dev/null; done
sleep 1
pkill -9 -x onvm_mgr_combined 2>/dev/null
for p in simple_forward bridge; do pkill -9 -f "examples/$p/build/$p" 2>/dev/null; done
for i in enp129s0f0np0 enp129s0f1np1; do
    ip link set dev "$i" xdpdrv off 2>/dev/null; ip link set dev "$i" xdp off 2>/dev/null
done
for m in $(mount | awk '/afxdp-combined-(traffic|capacity|idle)-huge/ {print $3}'); do umount "$m" && rmdir "$m"; done
rm -rf /var/run/dpdk/afxdp_combined_* 2>/dev/null
for i in enp129s0f0np0 enp129s0f1np1; do
    echo "$i: xdp=$(ip -d link show "$i" | grep -c prog/xdp) channels=$(ethtool -l "$i" | awk '/Current hardware/{c=1} c && /Combined:/{print $2; exit}')"
done
pgrep -a 'onvm_mgr|simple_forward|bridge' || echo "no manager/NF processes"
