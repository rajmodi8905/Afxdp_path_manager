#!/bin/bash
# P5 deployment (trimmed to fit the root window): Q, then A2O 64/1024/1518, O2A 1518, E5 64/1518, E4.
set -u
V=/var/lib/pr1-final; R=/home/raj.modi/xpm-next/xpm-next-run
OUT=$R/bench/results/p5-deployment; S=$OUT/sequence.tsv
export SUDO_UID=1005 SUDO_GID=1005 PYTHONDONTWRITEBYTECODE=1 GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0=$R
mkdir -p $OUT; cd $R
rec() { printf '%s\t%s\t%s\n' "$1" "$(TZ=Asia/Kolkata date +%FT%T)" "$2" >> $S; }
for n in enp129s0f0np0 enp129s0f1np1 enp193s0f0np0 enp193s0f1np1; do
  ! ip -d link show $n | grep -q prog/xdp || { rec halt leftover-xdp-$n; exit 1; }
done
STATE=$V/host-isolation.p5-$(date -u +%Y%m%dT%H%M%S).json
python3 -I $V/host_isolation.py apply --state $STATE --measure 1-31 --housekeeping 0 > $OUT/isolation.json || { rec halt isolation; exit 1; }
cleanup() { bash bench/p5/coexist_net.sh restore --state $OUT/e4-coexist/net >> $OUT/e4-restore.log 2>&1 || true
  python3 -I $V/host_isolation.py restore --state $STATE > $OUT/isolation-restore.json 2>&1; chown -R raj.modi: $OUT; }
trap 'exit 143' TERM INT; trap cleanup EXIT
P=bench/p5/point.sh; export P5_OUT=$OUT
$P q1-pass-rules zero_copy_ipc_o2a 64 56000 5 BENCH_XDP_PASS=tcp:5201 > $OUT/q.log 2>&1
$P q2-a2o zero_copy_ipc_a2o 64 56000 5 >> $OUT/q.log 2>&1
for v in combined_manager_native_only combined_manager_onvm_only zero_copy_ipc_o2a zero_copy_ipc_a2o; do
  $P q3-$v $v 1518 56000 5 >> $OUT/q.log 2>&1; done
$P q4-e5 e5_throughput_o2a 128 56000 5 >> $OUT/q.log 2>&1
$P q5-concurrent independent_concurrent 64 56000 5 BENCH_CONCURRENT_ACTIVE=both BENCH_CONCURRENT_ONVM_PPS=56000 >> $OUT/q.log 2>&1
python3 -I /var/lib/xpm-next/p5-qcheck.py $OUT/qual > $OUT/q-check.txt 2>&1; rc=$?; rec q $rc
[ $rc -eq 0 ] || exit 1
nd() { local name=$1; shift; python3 bench/review/ndrpdr.py --harness-root $R --implementation-root $R --output $OUT/$name "$@" >> $OUT/$name.log 2>&1; rec $name $?; }
nd a2o --variants zero_copy_ipc_a2o --sizes 64 1024 1518
nd o2a-1518 --variants zero_copy_ipc_o2a --sizes 1518
nd e5 --variants e5_throughput_o2a --sizes 64 1518 --generator-binary $R/bench/generator/capacitygen/build/bench_capacitygen
