#!/bin/bash
# As raj.modi: worktrees and builds for follow-ups C1, E1-E6 (docs/runbook-followups.md).
set -euo pipefail
G=/tmp/afxdp-pr1-review
B=/home/raj.modi/Afxdp_path_manager/bench/.build
RES=/home/raj.modi/Afxdp_path_manager/bench/results
E=$B/pr1-experiments; P=$B/pr1-experiments-profile
L=$HOME/pr1-final/followups-logs; mkdir -p $L
say() { echo "== $(date +%H:%M:%S) $*"; }
cd $G && git fetch -q origin experiments-final
[ -e $E ] || git worktree add -q -b experiments-run $E origin/experiments-final
[ -e $P ] || git worktree add -q --detach $P origin/experiments-final
want=$(git rev-parse origin/experiments-final)
for W in $E $P; do
  cd $W
  [ "$(git rev-parse HEAD)" = "$want" ] || git merge -q --ff-only origin/experiments-final
  [ -e bench/results ] || ln -s $RES bench/results
  mkdir -p bench/.build bench/baselines/open_netvm/build
  for b in open_netvm flash_vanilla kni_bridge; do [ -e bench/.build/$b ] || ln -s $B/$b bench/.build/$b; done
  cp -p $B/pr1-paper-final/bench/baselines/open_netvm/build/amma_onvm_l2fwd bench/baselines/open_netvm/build/
done
export RTE_SDK=/tmp/afxdp-pr1-review/dpdk PYTHONDONTWRITEBYTECODE=1
cd $E; say "release build $(git rev-parse --short HEAD)"
make build > $L/e-build.log 2>&1
make test > $L/e-test.log 2>&1 && tail -1 $L/e-test.log
python3 -I -m unittest discover -s bench/review -q > $L/e-review-tests.log 2>&1 || tail -3 $L/e-review-tests.log
bash bench/tests/run_measurement_tests.sh > $L/e-measure-tests.log 2>&1; tail -1 $L/e-measure-tests.log
say "generator (rx-series) build"
RTE_SDK=/home/raj.modi/Afxdp_path_manager/dpdk make -C bench/generator/capacitygen > $L/e-gen.log 2>&1
ls -l bench/generator/capacitygen/build/bench_capacitygen
say "upstream NFs (E5)"
for nf in payload_scan aes_encrypt; do make -C examples/upstream/$nf > $L/e-$nf.log 2>&1; done
ls examples/upstream/*/build/ | head
cd $P; say "profiling build"
EXTRA_CFLAGS='-fno-strict-aliasing -DAFXDP_PROFILE_DEMAND' make build > $L/p-build.log 2>&1
grep -c AFXDP_PROFILE_DEMAND $L/p-build.log || true
say "E2 PMD builds"
for v in fixed fixed-counters; do
  ONVM_AFXDP_BUILD_ROOT=$B/pr1-matched-baselines/bench/.build/onvm_af_xdp bash $E/bench/baselines/onvm_af_xdp/setup_pmd.sh $v > $L/e2-$v.log 2>&1
  tail -1 $L/e2-$v.log
done
for W in $E $P; do cd $W; [ -z "$(git status --porcelain)" ] || { git status --short; echo "$W not clean"; exit 1; }; done
say "ready $(cd $E && git rev-parse --short HEAD); manager $(sha256sum $E/onvm/onvm_mgr/build/onvm_mgr_combined | cut -c1-16), profiling $(sha256sum $P/onvm/onvm_mgr/build/onvm_mgr_combined | cut -c1-16)"
