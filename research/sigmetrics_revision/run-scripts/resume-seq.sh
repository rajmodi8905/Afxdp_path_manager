#!/bin/bash
# After the 03:31 IST freeze and 11:12 IST reboot: P4 first (most important), then E5 1518, E4, and E3 split last
# (E3 "both chains" was running when the host froze; it goes last so a repeat cannot cost the other runs).
set -u
V=/var/lib/pr1-final; XPM=/home/raj.modi/xpm-next/xpm-next-run; P4=/home/raj.modi/xpm-next/p4-onvm-native-adapter
R5=$XPM/bench/results/p5-deployment; S=$R5/sequence.tsv; I=$R5/inputs; I3=$R5/inputs-e3split
OUT4=$P4/bench/results/p4-adapter-run
GEN=$XPM/bench/generator/capacitygen/build/bench_capacitygen; ENV=/home/raj.modi/Afxdp_path_manager/bench/results/zero-copy-manager-20261202/inputs/paired.env
export SUDO_UID=1005 SUDO_GID=1005 PYTHONDONTWRITEBYTECODE=1 GIT_CONFIG_COUNT=2 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0=$P4 GIT_CONFIG_KEY_1=safe.directory GIT_CONFIG_VALUE_1=$XPM
rec() { printf '%s\t%s\t%s\n' "$1" "$(TZ=Asia/Kolkata date +%FT%T)" "$2" >> $S; }
rec resume-start "kernel=$(uname -r)"
for n in enp129s0f0np0 enp129s0f1np1 enp193s0f0np0 enp193s0f1np1; do
  ! ip -d link show $n | grep -q prog/xdp || { rec halt leftover-xdp-$n; exit 1; }
done
# The reboot cleared hugepages; put node 3 back to its pre-reboot 1024 (generators' node-2 pages are set by the harness).
h3=/sys/devices/system/node/node3/hugepages/hugepages-2048kB/nr_hugepages
[ "$(cat $h3)" -ge 1024 ] || echo 1024 > $h3
rec hugepages-node3 "$(cat $h3)"
prep() { sync; echo 1 > /proc/sys/vm/drop_caches; echo 1 > /proc/sys/vm/compact_memory; }
iso() { CUR=$1; python3 -I $V/host_isolation.py apply --state $1 --measure 1-31 --housekeeping 0; }
unis() { python3 -I $V/host_isolation.py restore --state $1; local r=$?; CUR=; return $r; }
CUR=
fin() { [ -n "$CUR" ] && unis $CUR > $R5/isolation-restore-halt.json 2>&1; chown -R raj.modi: $R5 $OUT4 2>/dev/null; }
trap 'exit 143' TERM INT; trap fin EXIT
# A stage that fails within 10 minutes is a setup problem: halt instead of running the rest.
gate() { local rc=$1 t0=$2 name=$3; [ $rc -eq 0 ] && return 0; [ $(( $(date +%s) - t0 )) -lt 600 ] && { rec halt "$name-fast-fail"; exit 1; }; return 0; }
# ---- P4: competing ONVM adapter (TX zero-copy qualification, optional; then the main campaign).
mkdir -p $OUT4; chown raj.modi: $OUT4
[ -d $OUT4/txpath ] && mv $OUT4/txpath $OUT4/txpath-aside-$(date +%s)
[ -d $OUT4/main ] && mv $OUT4/main $OUT4/main-aside-$(date +%s)
prep; ST=$V/host-isolation.p4r-$(date -u +%Y%m%dT%H%M%S).json
T4=$(date +%s)
if iso $ST > $OUT4/isolation.json; then
  ( cd $P4
    python3 bench/review/adapter_campaign.py --output $OUT4/txpath --generator $GEN --implementation-root $XPM \
      --baseline $P4/bench/.build/onvm_af_xdp --pmd fixed-txpath --paired-env $ENV --qualify-only > $OUT4/txpath.log 2>&1; rec p4-txpath $?
    # Retry only a point whose DUT process was slow to exit after a completed measurement; keep the attempt aside.
    for attempt in 1 2 3 4; do
      python3 bench/review/adapter_campaign.py --output $OUT4/main --generator $GEN --implementation-root $XPM \
        --baseline $P4/bench/.build/onvm_af_xdp --pmd fixed --paired-env $ENV >> $OUT4/main.log 2>&1; rc=$?
      [ $rc -eq 0 ] && break
      cur=$(python3 -I -c "import json,sys;d=json.load(open(sys.argv[1]));c=d.get('current') or {};print(c.get('directory',''))" $OUT4/main/campaign-status.json 2>/dev/null || true)
      d=; [ -n "$cur" ] && d=$OUT4/main/$cur
      if [ $attempt -lt 4 ] && [ -n "$d" ] && [ -e "$d.log" ] && grep -q "did not stop gracefully" "$d.log"; then
        mkdir -p $OUT4/aside; mv "$d" "$d.log" $OUT4/aside/ 2>/dev/null; mv $OUT4/aside/$(basename $d) $OUT4/aside/$(basename $d)-slowstop-$attempt
        mv $OUT4/aside/$(basename $d).log $OUT4/aside/$(basename $d)-slowstop-$attempt.log; rec p4-retry "$attempt $(basename $d)"; continue
      fi
      break
    done; rec p4-main $rc )
  [ "$(tail -1 $S | cut -f3)" = 0 ] || { [ $(( $(date +%s) - T4 )) -lt 900 ] && { rec halt p4-fast-fail; exit 1; }; }
  unis $ST > $OUT4/isolation-restore.json 2>&1
else rec p4-halt isolation; fi
chown -R raj.modi: $OUT4
cd $XPM
# ---- E5 at 1518 B, fresh campaign.
T=$(date +%s); prep; ST=$V/host-isolation.e5r-$(date -u +%Y%m%dT%H%M%S).json
if iso $ST > $R5/isolation-e5b.json; then
  python3 bench/review/ndrpdr.py --harness-root $XPM --implementation-root $XPM --output $R5/e5-1518 --variants e5_throughput_o2a --sizes 1518 \
    --generator-binary $GEN >> $R5/e5-1518.log 2>&1; rc=$?; rec e5-1518 $rc; gate $rc $T e5-1518
  unis $ST > $R5/isolation-restore-e5b.json 2>&1
else rec e5-halt isolation; fi
chown -R raj.modi: $R5
# ---- E4: no-load TCP check (one channel vs TCP queue), then the full rerun with the TCP queue.
T=$(date +%s); prep; ST=$V/host-isolation.e4r-$(date -u +%Y%m%dT%H%M%S).json
if iso $ST > $R5/isolation-e4r.json; then
  C=$R5/e4-check; mkdir -p $C
  Q="--experiment e4 --variant zero_copy_ipc_o2a --sizes 64 --pdr 64=3650000 --cases tcp_kernel_only tcp_xpm_idle --repetitions 3 --inputs $I"
  bash bench/p5/coexist_net.sh setup --pair dpdk --state $C/net-b >> $C/log 2>&1 && python3 bench/p5/sequencer.py run $Q --output $C/one-channel >> $C/log 2>&1; rec e4-check-b $?
  bash bench/p5/coexist_net.sh restore --state $C/net-b >> $C/log 2>&1
  bash bench/p5/coexist_net.sh setup --pair dpdk --tcp-queue 23 --state $C/net-c >> $C/log 2>&1 && python3 bench/p5/sequencer.py run $Q --tcp-queue --coexist-state $C/net-c --output $C/tcp-queue >> $C/log 2>&1; rec e4-check-c $?
  bash bench/p5/coexist_net.sh restore --state $C/net-c >> $C/log 2>&1
  bash bench/p5/coexist_net.sh setup --pair dpdk --tcp-queue 23 --state $R5/e4-v2/net >> $R5/e4-v2.log 2>&1 && bash bench/p5/coexist_net.sh verify --state $R5/e4-v2/net >> $R5/e4-v2.log 2>&1 && \
    python3 bench/p5/sequencer.py run --experiment e4 --variant zero_copy_ipc_o2a --sizes 64 --fractions 0.5 0.9 --pdr 64=3650000 --tcp-queue --coexist-state $R5/e4-v2/net --inputs $I --output $R5/e4-v2 >> $R5/e4-v2.log 2>&1; rc=$?; rec e4-v2 $rc
  [ $rc -eq 0 ] || [ $(( $(date +%s) - T )) -ge 600 ] || { bash bench/p5/coexist_net.sh restore --state $R5/e4-v2/net >> $R5/e4-v2.log 2>&1; rec halt e4-fast-fail; exit 1; }
  bash bench/p5/coexist_net.sh restore --state $R5/e4-v2/net >> $R5/e4-v2.log 2>&1
  unis $ST > $R5/isolation-restore-e4r.json 2>&1
else rec e4-halt isolation; fi
chown -R raj.modi: $R5
# ---- E3 split-IRQ, last (fresh output; the partial run from before the freeze is kept aside).
[ -d $R5/e3-split ] && mkdir -p $R5/aside && mv $R5/e3-split $R5/aside/e3-split-prefreeze-$(date +%s)
prep; ST=$V/host-isolation.e3r-$(date -u +%Y%m%dT%H%M%S).json
if iso $ST > $R5/isolation-e3r.json; then
  python3 bench/p5/sequencer.py run --experiment e3 --sizes 64 --native-pdr 64=3953197 --onvm-pdr 64=3858358 --split-irq --inputs $I3 --output $R5/e3-split >> $R5/e3-split.log 2>&1; rec e3-split $?
  unis $ST > $R5/isolation-restore-e3r.json 2>&1
else rec e3-halt isolation; fi
chown -R raj.modi: $R5
rec resume-done 0
