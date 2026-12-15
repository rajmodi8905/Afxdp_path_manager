#!/bin/bash
# As raj.modi: check the hardware is idle, apply host isolation, start sequence.sh as unit pr1-followups.
set -euo pipefail
RES=/home/raj.modi/Afxdp_path_manager/bench/results
F=$RES/paper-followups-20261214
E=/home/raj.modi/Afxdp_path_manager/bench/.build/pr1-experiments
V=/var/lib/pr1-final
for u in pr1-paper-final pr1-followups pr1-nfkill-series pr1-profile-series; do ! systemctl is-active -q $u || { echo "$u active"; exit 1; }; done
flock -n $RES/.paper-hardware.lock true || { echo "hardware lock held"; exit 1; }
for n in enp129s0f0np0 enp129s0f1np1 enp193s0f0np0 enp193s0f1np1; do ! ip -d link show $n | grep -q prog/xdp || { echo "XDP on $n"; exit 1; }; done
pgrep -x irqbalance >/dev/null || { echo "irqbalance not running"; exit 1; }
for W in $E $E-profile; do (cd $W && [ -z "$(git status --porcelain)" ]) || { echo "$W not clean"; exit 1; }; done
mkdir -p $F && cp ~/pr1-final/followups/steps.txt $F/steps.txt
sudo -n install -o root -g root -m 0755 ~/pr1-final/followups/sequence.sh ~/pr1-final/followups/nfkill-e6.sh ~/pr1-final/followups/smoke-e.sh $V/
sudo -n python3 -I -c "import json,sys; d=json.load(open('$V/host-isolation.json')); sys.exit(0 if d.get('restored') else 1)" || { echo "previous isolation not restored"; exit 1; }
sudo -n mv -n $V/host-isolation.json $V/host-isolation.r3-$(date -u +%Y%m%dT%H%M%SZ).json
sudo -n python3 -I $V/host_isolation.py apply --state $V/host-isolation.json --measure 1-31 --housekeeping 0 > /tmp/fu-isolation.json
echo "isolation: boost=$(cat /sys/devices/system/cpu/cpufreq/boost) $(systemctl show -p AllowedCPUs user.slice)"
sudo -n systemd-run --unit=pr1-followups --slice=afxdpbench.slice -E SUDO_UID=1005 -E PYTHONDONTWRITEBYTECODE=1 \
  -E AFXDP_BASELINE_DPDK_SDK=/home/raj.modi/Afxdp_path_manager/dpdk -p TimeoutStopSec=900 \
  -p "ExecStopPost=/usr/bin/python3 -I $V/host_isolation.py restore --state $V/host-isolation.json" \
  --working-directory=$E /bin/bash $V/sequence.sh
sleep 15; systemctl is-active pr1-followups; cat $F/sequence.tsv
