#!/bin/bash
# Head-to-head O2A vs KNI with the final campaign's loss-load protocol, on the isolated host.
set -u
R=/home/raj.modi/Afxdp_path_manager/bench/.build/pr1-paper-final
V=/var/lib/pr1-final
OUT=${OUT:-/home/raj.modi/Afxdp_path_manager/bench/results/o2a-kni-check-20261212}
STATE=$V/host-isolation.knicheck-$(date -u +%H%M%S).json
SIZES=${SIZES:-64 1024}
python3 -I $V/host_isolation.py apply --state $STATE --measure 1-31 --housekeeping 0 || exit 1
trap 'python3 -I $V/host_isolation.py restore --state $STATE' EXIT
cd $R
python3 $R/bench/review/ndrpdr.py --harness-root $R --implementation-root $R --output $OUT \
  --variants ${VARIANTS:-zero_copy_ipc_o2a kni_physical_recirculation} --sizes $SIZES
rc=$?
chown -R raj.modi: $OUT
exit $rc
