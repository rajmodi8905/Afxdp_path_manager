#!/bin/bash
# As raj.modi: build xpm-next-run for P5 and stage P4's PMD builds.
set -u
W=~/xpm-next/xpm-next-run; L=~/xpm-next/build-logs; mkdir -p $L
B=/home/raj.modi/Afxdp_path_manager/bench/.build
cd $W
export RTE_SDK=/tmp/afxdp-pr1-review/dpdk RTE_TARGET=x86_64-native-linuxapp-gcc MAKEFLAGS=-j16 PYTHONDONTWRITEBYTECODE=1
./scripts/build.sh > $L/build.log 2>&1; echo "build rc=$?"
( cd bench/generator/capacitygen && RTE_SDK=$HOME/Afxdp_path_manager/dpdk RTE_TARGET=x86_64-generator-linuxapp-gcc make -j8 ) > $L/gen.log 2>&1; echo "gen rc=$?"
./scripts/test_afxdp_units.sh > $L/units.log 2>&1; echo "units rc=$? $(tail -1 $L/units.log)"
./scripts/test.sh > $L/test.log 2>&1; echo "test rc=$? $(tail -1 $L/test.log)"
python3 bench/p5/sequencer.py prepare-inputs --implementation-root $W \
  --generator-binary $W/bench/generator/capacitygen/build/bench_capacitygen \
  --profile ~/Afxdp_path_manager/bench/results/zero-copy-manager-20261202/inputs/paired.env \
  --inputs $W/bench/results/p5-deployment/inputs > $L/inputs.log 2>&1; echo "inputs rc=$? $(tail -1 $L/inputs.log)"
P4=~/xpm-next/p4-onvm-native-adapter/bench/.build/onvm_af_xdp
[ -e $P4/pmd/fixed ] || { mkdir -p $P4/pmd && cp -a $B/pr1-matched-baselines/bench/.build/onvm_af_xdp/pmd/fixed $P4/pmd/; }; echo "pmd fixed copied rc=$?"
( cd ~/xpm-next/p4-onvm-native-adapter && ONVM_AFXDP_BUILD_ROOT=$P4 MAKEFLAGS=-j16 bash bench/baselines/onvm_af_xdp/setup_pmd.sh fixed-txpath ) > $L/pmd-txpath.log 2>&1; echo "txpath rc=$? $(tail -1 $L/pmd-txpath.log)"
git -C $W status --porcelain | head -5
echo BUILD-DONE
