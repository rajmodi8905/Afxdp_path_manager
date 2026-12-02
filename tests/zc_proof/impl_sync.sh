#!/bin/bash
# Copy this working tree (sources only) to ~/zc_impl on the DUT for building and
# hardware tests. The DUT's own checkout is never touched. DPDK is symlinked from
# the DUT checkout's pinned submodule.
set -euo pipefail
cd "$(dirname "$0")/../.."
rsync -rlpD --checksum --delete \
    --exclude .git --exclude /dpdk --exclude '/logs' --exclude 'build/' --exclude '*.o' --exclude '*.a' \
    --exclude 'x86_64-native-linuxapp-gcc/' --exclude '/bench/results' --exclude '/tests/zc_proof/results' \
    --exclude '/tests/zc_proof/build' --exclude '__pycache__' \
    ./ raj.modi@amma.iitgn.ac.in:zc_impl/
ssh -o BatchMode=yes raj.modi@amma.iitgn.ac.in \
    '[ -L ~/zc_impl/dpdk ] || { rmdir ~/zc_impl/dpdk 2>/dev/null; ln -s ~/Afxdp_path_manager/dpdk ~/zc_impl/dpdk; }'
