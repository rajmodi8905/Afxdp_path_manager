#!/bin/bash
# Reruns after the testing fixes, then P4: E5 1518 resume, E3 split-IRQ, E4 one-channel check + tcp-queue rerun, then P4 (txpath optional, main).
set -u
V=/var/lib/pr1-final; R=/home/raj.modi/xpm-next/xpm-next-run; H=f716e99d99700e03ff9eb7c580a82352393a314f
OUT=$R/bench/results/p5-deployment; S=$OUT/sequence.tsv; I=$OUT/inputs; I3=$OUT/inputs-e3split
PROFILE=/home/raj.modi/Afxdp_path_manager/bench/results/zero-copy-manager-20261202/inputs/paired.env
export SUDO_UID=1005 SUDO_GID=1005 PYTHONDONTWRITEBYTECODE=1 GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0=$R
rec() { printf '%s\t%s\t%s\n' "$1" "$(TZ=Asia/Kolkata date +%FT%T)" "$2" >> $S; }
cd $R
runuser -u raj.modi -- bash -c '
  set -e; cd '"$R"'; git fetch -q https://github.com/rajmodi8905/Afxdp_path_manager.git xpm-next-run; git checkout -q --detach '"$H"'
  sed -e "s/^DUT_BENCH_CPUS=.*/DUT_BENCH_CPUS=22-31/" -e "s/^GEN_BENCH_CPUS=.*/GEN_BENCH_CPUS=1-21/" '"$PROFILE"' > ../paired-e3split.env
  [ -d '"$I3"' ] && mv '"$I3"' '"$OUT"'/aside/inputs-e3split-$(date +%s) || true
  python3 bench/p5/sequencer.py prepare-inputs --implementation-root '"$R"' --generator-binary '"$R"'/bench/generator/capacitygen/build/bench_capacitygen --profile ../paired-e3split.env --inputs '"$I3"' > ../build-logs/inputs-e3split.log 2>&1'
rc=$?; rec fix-prep $rc; [ $rc -eq 0 ] || exit 1
for n in enp129s0f0np0 enp129s0f1np1 enp193s0f0np0 enp193s0f1np1; do
  ! ip -d link show $n | grep -q prog/xdp || { rec halt leftover-xdp-$n; exit 1; }
done
sync; echo 1 > /proc/sys/vm/drop_caches; echo 1 > /proc/sys/vm/compact_memory
STATE=$V/host-isolation.fix-$(date -u +%Y%m%dT%H%M%S).json
python3 -I $V/host_isolation.py apply --state $STATE --measure 1-31 --housekeeping 0 > $OUT/isolation-fix.json || { rec halt isolation; exit 1; }
cleanup() { for d in e4-check/net-b e4-check/net-c e4-v2/net; do [ -d $OUT/$d ] && bash bench/p5/coexist_net.sh restore --state $OUT/$d >> $OUT/e4-v2-restore.log 2>&1; done
  python3 -I $V/host_isolation.py restore --state $STATE > $OUT/isolation-restore-fix.json 2>&1; chown -R raj.modi: $OUT; }
trap 'exit 143' TERM INT; trap cleanup EXIT
# E5 1518 B: move the unrecorded failed point aside, resume.
F=$OUT/e5/points/e5_throughput_o2a/1518/00053-survey-500000-r1
[ -e $F ] && { mkdir -p $OUT/aside/e5-failed; mv $F $F.log $OUT/aside/e5-failed/ 2>/dev/null; }
python3 bench/review/ndrpdr.py --harness-root $R --implementation-root $R --output $OUT/e5 --variants e5_throughput_o2a --sizes 64 1518   --generator-binary $R/bench/generator/capacitygen/build/bench_capacitygen >> $OUT/e5.log 2>&1; rec e5-resume $?
# E3 with one queue-IRQ core per DUT port.
python3 bench/p5/sequencer.py run --experiment e3 --sizes 64 --native-pdr 64=3953197 --onvm-pdr 64=3858358 --split-irq --inputs $I3 --output $OUT/e3-split >> $OUT/e3-split.log 2>&1; rec e3-split $?
# E4: no-load TCP check, one channel vs TCP queue, then the full rerun with the TCP queue.
C=$OUT/e4-check; mkdir -p $C
Q="--experiment e4 --variant zero_copy_ipc_o2a --sizes 64 --pdr 64=3650000 --cases tcp_kernel_only tcp_xpm_idle --repetitions 3 --inputs $I"
bash bench/p5/coexist_net.sh setup --pair dpdk --state $C/net-b >> $C/log 2>&1 && python3 bench/p5/sequencer.py run $Q --output $C/one-channel >> $C/log 2>&1; rec e4-check-b $?
bash bench/p5/coexist_net.sh restore --state $C/net-b >> $C/log 2>&1
bash bench/p5/coexist_net.sh setup --pair dpdk --tcp-queue 23 --state $C/net-c >> $C/log 2>&1 && python3 bench/p5/sequencer.py run $Q --tcp-queue --coexist-state $C/net-c --output $C/tcp-queue >> $C/log 2>&1; rec e4-check-c $?
bash bench/p5/coexist_net.sh restore --state $C/net-c >> $C/log 2>&1
bash bench/p5/coexist_net.sh setup --pair dpdk --tcp-queue 23 --state $OUT/e4-v2/net >> $OUT/e4-v2.log 2>&1 && bash bench/p5/coexist_net.sh verify --state $OUT/e4-v2/net >> $OUT/e4-v2.log 2>&1 &&   python3 bench/p5/sequencer.py run --experiment e4 --variant zero_copy_ipc_o2a --sizes 64 --fractions 0.5 0.9 --pdr 64=3650000 --tcp-queue --coexist-state $OUT/e4-v2/net --inputs $I --output $OUT/e4-v2 >> $OUT/e4-v2.log 2>&1; rec e4-v2 $?
bash bench/p5/coexist_net.sh restore --state $OUT/e4-v2/net >> $OUT/e4-v2.log 2>&1
cleanup; trap - EXIT
exec /var/lib/xpm-next/p4-seq.sh
