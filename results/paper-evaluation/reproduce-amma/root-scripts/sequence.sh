#!/bin/bash
# Follow-up runs after r3 (docs/runbook-followups.md), one at a time, as root in unit pr1-followups.
# Steps are read from $F/steps.txt before each step, so steps can be appended while it runs.
# A failed step is recorded and the next one starts; leftover XDP on a test port halts the sequence.
set -u
B=/home/raj.modi/Afxdp_path_manager/bench/.build
RES=/home/raj.modi/Afxdp_path_manager/bench/results
F=$RES/paper-followups-20261214
E=$B/pr1-experiments; P=$B/pr1-experiments-profile; Z=$B/pr1-paper-final
MB=$B/pr1-matched-baselines/bench/.build/onvm_af_xdp
R3=$RES/paper-final-r3-20261212/01-loss-load/inputs
GEN=$R3/bench_capacitygen
SDK=/tmp/afxdp-pr1-review/dpdk
PY=/usr/bin/python3
export PYTHONDONTWRITEBYTECODE=1
mkdir -p $F/logs
STATUS=$F/sequence.tsv
[ -e $STATUS ] || printf 'step\tstart_ist\tend_ist\trc\n' > $STATUS
ndr() { $PY $E/bench/review/ndrpdr.py --harness-root $E "$@"; }
run_step() {
  case $1 in
    c1q) $PY $E/bench/review/copy_profiles.py --output $F/c1-copy-attribution --copy-root /home/raj.modi/zc_bench_base \
           --zero-root $Z --zero-revision 033c6009ad3a14729725183be5cd322a3c6b598a --generator $GEN \
           --config $R3/standalone.env --qualify-only ;;
    c1a) awk -F'\t' '$1=="c1q" && $4==0 {ok=1} END {exit !ok}' $STATUS || { echo "c1q did not pass"; return 3; }
         $PY $E/bench/review/copy_profiles.py --output $F/c1-copy-attribution --copy-root /home/raj.modi/zc_bench_base \
           --zero-root $Z --zero-revision 033c6009ad3a14729725183be5cd322a3c6b598a --generator $GEN \
           --config $R3/standalone.env ;;
    e1)  ndr --implementation-root $E --output $F/e1-copy-crossing --variants zero_copy_ipc_o2a --crossing-copy ;;
    e1z) ndr --implementation-root $E --output $F/e1z-zero-crossing --variants zero_copy_ipc_o2a --sizes 64 1024 ;;
    e2)  BENCH_ONVM_AFXDP_PMD=fixed $PY $E/bench/review/matched_baselines.py --output $F/e2-pmd-fixed \
           --generator $RES/review-full-20261203/01-loss-load/inputs/bench_capacitygen --baseline $MB \
           --implementation-sdk $SDK --kinds onvm-af-xdp ;;
    e3d) ndr --implementation-root $P --output $F/e3-demand --sizes 64 \
           --variants combined_manager_native_only combined_manager_onvm_only zero_copy_ipc_o2a ;;
    e3s-*) w=${1#e3s-}; ndr --implementation-root $E --output $F/e3-spin-$w --variants combined_manager_native_only \
           --sizes 64 --nf-spin-ns $w --nf-spin-index 1 ;;
    e5)  ( cd $E && BENCH_E5_REAL_NFS=1 flock -n $RES/.paper-hardware.lock bench/manager/combined/run.sh \
           --output $F/e5-real-nfs --duration 10 --rate-pps 100 --warmup 0 ) ;;
    e6)  bash /var/lib/pr1-final/nfkill-e6.sh ;;
    *)   echo "unknown step $1"; return 2 ;;
  esac
}
clean_hw() {
  for n in enp129s0f0np0 enp129s0f1np1 enp193s0f0np0 enp193s0f1np1; do
    ! ip -d link show $n | grep -q prog/xdp || { echo "XDP left on $n"; return 1; }
  done
  for p in $(pgrep -x irqbalance); do grep -q '^State:.*T' /proc/$p/status && kill -CONT $p; done
  return 0
}
while :; do
  next=""
  for s in $(grep -v '^#' $F/steps.txt); do
    awk -F'\t' -v s=$s '$1==s {f=1} END {exit !f}' $STATUS || { next=$s; break; }
  done
  [ -n "$next" ] || break
  clean_hw || { printf '%s\t%s\t%s\t%s\n' HALT "$(TZ=Asia/Kolkata date +%FT%T)" - leftover-xdp >> $STATUS; exit 1; }
  start=$(TZ=Asia/Kolkata date +%FT%T)
  echo "== $start start $next"
  run_step $next > $F/logs/$next.log 2>&1; rc=$?
  printf '%s\t%s\t%s\t%s\n' $next $start "$(TZ=Asia/Kolkata date +%FT%T)" $rc >> $STATUS
  echo "== $(TZ=Asia/Kolkata date +%T) end $next rc=$rc"
done
chown -R raj.modi: $F 2>/dev/null
echo "== $(TZ=Asia/Kolkata date +%T) all steps done"
