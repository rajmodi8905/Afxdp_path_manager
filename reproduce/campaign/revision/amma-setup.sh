#!/bin/bash
# Prepare ~/xpm-next/release-fixes on amma for the fix campaign. Runs as raj.modi;
# only the final qualification uses sudo. Safe to re-run.
set -euo pipefail
R=$HOME/xpm-next/release-fixes
P=$HOME/xpm-next/p4-onvm-native-adapter
I=$HOME/xpm-next/fix-inputs
E2=$P/bench/results/sigmetrics27-e2-20261219T121210Z/inputs
L=$HOME/xpm-next/build-logs
export RTE_SDK=$HOME/Afxdp_path_manager/dpdk RTE_TARGET=x86_64-native-linuxapp-gcc JOBS=16
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$L"
cd "$R"
git pull -q --ff-only
git log --oneline -1
[[ -z $(git status --porcelain) ]] || { echo "release-fixes checkout is dirty"; git status --porcelain; exit 1; }

echo "== build manager, BPF object and example NFs"
./scripts/build.sh > "$L/release-fixes-build.log" 2>&1
for nf in next_forward; do make -C "examples/$nf" > "$L/release-fixes-$nf.log" 2>&1; done
for nf in payload_scan aes_encrypt; do
    [[ -d examples/upstream/$nf ]] && make -C "examples/upstream/$nf" > "$L/release-fixes-$nf.log" 2>&1 || true
done
ls -l onvm/onvm_mgr/build/onvm_mgr_combined onvm/onvm_mgr/afxdp/af_xdp_kern.o \
      examples/simple_forward/build/simple_forward examples/bridge/build/bridge \
      examples/next_forward/build/next_forward
ls -l examples/upstream/*/build/* 2>/dev/null | head -4 || true

echo "== ceiling baselines"
make -C bench/baselines/xdp_tx > "$L/release-fixes-xdp_tx.log" 2>&1 && echo "xdp_tx built" || echo "xdp_tx BUILD FAILED"
# l2fwd needs the mlx5-enabled generator SDK target, not the manager's target.
make -C bench/baselines/dpdk_l2fwd RTE_TARGET=x86_64-generator-linuxapp-gcc > "$L/release-fixes-dpdk_l2fwd.log" 2>&1 \
    && echo "dpdk_l2fwd built" || echo "dpdk_l2fwd BUILD FAILED"

echo "== adapter host against this tree"
bash bench/baselines/onvm_native_adapter/build.sh > "$L/release-fixes-adapter.log" 2>&1
tail -1 "$L/release-fixes-adapter.log"

echo "== inputs: new manager and BPF object, archived generator"
mkdir -p "$I"
cp onvm/onvm_mgr/build/onvm_mgr_combined onvm/onvm_mgr/afxdp/af_xdp_kern.o "$I/"
cp "$E2/bench_capacitygen" "$I/"
sha256sum "$I"/* | cut -c1-16
mkdir -p bench/results/zero-copy-manager-20261202
[[ -d bench/results/zero-copy-manager-20261202/inputs ]] || \
    cp -a "$HOME/Afxdp_path_manager/bench/results/zero-copy-manager-20261202/inputs" bench/results/zero-copy-manager-20261202/

echo "== local tests"
make test > "$L/release-fixes-test.log" 2>&1 && echo "make test PASS" || { echo "make test FAILED"; tail -20 "$L/release-fixes-test.log"; exit 1; }
bash bench/tests/run_measurement_tests.sh > "$L/release-fixes-measure.log" 2>&1 && echo "measurement tests PASS"

echo "== provenance checks"
(cd bench/review && python3 -I - <<'PY'
import sys
sys.path.insert(0, "../baselines/onvm_af_xdp"); sys.path.insert(0, "../baselines/onvm_native_adapter")
import pmd_build, build_record
from pathlib import Path
b = Path("../.build/onvm_af_xdp").resolve()
pmd_build.verify(b, "fixed"); build_record.verify(b); print("pmd and adapter provenance OK")
PY
)
[[ -z $(git status --porcelain) ]] || { echo "build left the checkout dirty"; git status --porcelain; exit 1; }
echo "SETUP DONE"
