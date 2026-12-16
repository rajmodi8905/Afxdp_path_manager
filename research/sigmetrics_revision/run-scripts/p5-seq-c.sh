#!/bin/bash
# P5 part C: after part B (A2O, O2A 1518) ends: rebuild manager (flow_monitor fix), requalify E5 + concurrent, then E5, E3 (64 B), E4 (64 B).
set -u
V=/var/lib/pr1-final; R=/home/raj.modi/xpm-next/xpm-next-run
OUT=$R/bench/results/p5-deployment; S=$OUT/sequence.tsv; I=$OUT/inputs
export SUDO_UID=1005 SUDO_GID=1005 PYTHONDONTWRITEBYTECODE=1 GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0=$R
rec() { printf '%s\t%s\t%s\n' "$1" "$(TZ=Asia/Kolkata date +%FT%T)" "$2" >> $S; }
while systemctl is-active -q xpm-p5-seq3; do sleep 60; done
cd $R
runuser -u raj.modi -- env RTE_SDK=/tmp/afxdp-pr1-review/dpdk RTE_TARGET=x86_64-native-linuxapp-gcc MAKEFLAGS=-j16 bash -c '
  set -e; cd '"$R"'; git checkout -q --detach f00c97c9; ./scripts/build.sh > ../build-logs/build-c.log 2>&1
  ./scripts/test_afxdp_units.sh > ../build-logs/units-c.log 2>&1
  mv '"$I"' '"$OUT"'/aside/inputs-before-c
  python3 bench/p5/sequencer.py prepare-inputs --implementation-root '"$R"' --generator-binary '"$R"'/bench/generator/capacitygen/build/bench_capacitygen --profile /home/raj.modi/Afxdp_path_manager/bench/results/zero-copy-manager-20261202/inputs/paired.env --inputs '"$I"' > ../build-logs/inputs-c.log 2>&1'
rc=$?; rec build-c $rc; [ $rc -eq 0 ] || exit 1
for n in enp129s0f0np0 enp129s0f1np1 enp193s0f0np0 enp193s0f1np1; do
  ! ip -d link show $n | grep -q prog/xdp || { rec halt leftover-xdp-$n; exit 1; }
done
STATE=$V/host-isolation.p5c-$(date -u +%Y%m%dT%H%M%S).json
python3 -I $V/host_isolation.py apply --state $STATE --measure 1-31 --housekeeping 0 > $OUT/isolation-c.json || { rec halt isolation; exit 1; }
cleanup() { bash bench/p5/coexist_net.sh restore --state $OUT/e4-coexist/net >> $OUT/e4-restore.log 2>&1 || true
  python3 -I $V/host_isolation.py restore --state $STATE > $OUT/isolation-restore-c.json 2>&1; chown -R raj.modi: $OUT; }
trap 'exit 143' TERM INT; trap cleanup EXIT
mv $OUT/qual $OUT/aside/qual-1830
P=bench/p5/point.sh; export P5_OUT=$OUT
$P q4-e5 e5_throughput_o2a 128 56000 5 > $OUT/qc.log 2>&1
$P q5-concurrent independent_concurrent 64 56000 5 BENCH_CONCURRENT_ACTIVE=both BENCH_CONCURRENT_ONVM_PPS=56000 >> $OUT/qc.log 2>&1
$P q1-pass-rules zero_copy_ipc_o2a 64 56000 5 BENCH_XDP_PASS=tcp:5201 >> $OUT/qc.log 2>&1
python3 -I /var/lib/xpm-next/p5-qcheck.py $OUT/qual > $OUT/qc-check.txt 2>&1; rc=$?; rec qc $rc
grep -q "FAILED:.*q4" $OUT/qc-check.txt && e5ok=0 || e5ok=1
grep -q "FAILED:.*q5" $OUT/qc-check.txt && e3ok=0 || e3ok=1
nd() { local name=$1; shift; python3 bench/review/ndrpdr.py --harness-root $R --implementation-root $R --output $OUT/$name "$@" >> $OUT/$name.log 2>&1; rec $name $?; }
[ $e5ok = 1 ] && nd e5 --variants e5_throughput_o2a --sizes 64 1518 --generator-binary $R/bench/generator/capacitygen/build/bench_capacitygen
[ $e3ok = 1 ] && { python3 bench/p5/sequencer.py run --experiment e3 --sizes 64 --native-pdr 64=3953197 --onvm-pdr 64=3858358 --inputs $I --output $OUT/e3-concurrent >> $OUT/e3.log 2>&1; rec e3 $?; }
bash bench/p5/coexist_net.sh setup --pair dpdk --state $OUT/e4-coexist/net >> $OUT/e4.log 2>&1 && bash bench/p5/coexist_net.sh verify --state $OUT/e4-coexist/net >> $OUT/e4.log 2>&1 \
  && { python3 bench/p5/sequencer.py run --experiment e4 --variant zero_copy_ipc_o2a --sizes 64 --pdr 64=3650000 --inputs $I --output $OUT/e4-coexist >> $OUT/e4.log 2>&1; rec e4 $?; } || rec e4-net-setup 1
bash bench/p5/coexist_net.sh restore --state $OUT/e4-coexist/net >> $OUT/e4-restore.log 2>&1; rec e4-net-restore $?
