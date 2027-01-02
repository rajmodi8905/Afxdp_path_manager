#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
# Build pmd/fixed-fastpoll from the finished pmd/fixed: the same DPDK and packet path, with an
# OpenNetVM manager and forwarding NF that poll their control messages as often as XPM does
# (onvm-control-polling.patch). Run as the repository user. It needs no NIC and no root.
set -euo pipefail
script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../../.." && pwd)
build_root=${ONVM_AFXDP_BUILD_ROOT:-"$repo_dir/bench/.build/onvm_af_xdp"}
target=x86_64-afxdp-onvm-linuxapp-gcc
variant=fixed-fastpoll
root="$build_root/pmd/$variant"
((EUID != 0)) || { echo 'Build as the repository user.' >&2; exit 77; }
python3 "$script_dir/pmd_build.py" verify "$build_root" fixed >/dev/null
[[ -d $root ]] || cp -a --reflink=auto "$build_root/pmd/fixed" "$root"
rm -f "$root/build-manifest.json"
upstream="$root/upstream"
dpdk="$upstream/dpdk"
git -C "$upstream" checkout -q -- onvm
patch -d "$upstream" -p1 --batch --forward --no-backup-if-mismatch <"$script_dir/onvm-control-polling.patch"
arguments=(RTE_SDK="$dpdk" RTE_TARGET="$target" ONVM_HOME="$upstream" USER_FLAGS=-fcommon)
make -C "$upstream/onvm/lib" "${arguments[@]}" O="$upstream/onvm/lib/build"
make -C "$upstream/onvm/onvm_nflib" "${arguments[@]}" O="$upstream/onvm/onvm_nflib/build"
cp "$upstream/onvm/lib/build/libonvmhelper.a" "$upstream/onvm/lib/$target/libonvmhelper.a"
cp "$upstream/onvm/lib/build/libonvmhelper.a" "$upstream/onvm/lib/$target/lib/libonvmhelper.a"
cp "$upstream/onvm/onvm_nflib/build/libonvm.a" "$upstream/onvm/onvm_nflib/$target/libonvm.a"
rm -f "$upstream/onvm/onvm_mgr/build/onvm_mgr" "$upstream/onvm/onvm_mgr/build/app/onvm_mgr"
make -C "$upstream/onvm/onvm_mgr" "${arguments[@]}" \
    EXTRA_LDFLAGS="--wrap=rte_eth_dev_configure --wrap=rte_eth_dev_adjust_nb_rx_tx_desc --wrap=rte_eth_rx_queue_setup --wrap=rte_eth_tx_queue_setup --wrap=xsk_socket__create --wrap=xsk_socket__delete --wrap=rte_mempool_create $root/build/initialization.o"
make -C "$repo_dir/bench/baselines/open_netvm" "${arguments[@]}" REPO_DIR="$repo_dir" O="$root/nf"
manager="$upstream/onvm/onvm_mgr/build/onvm_mgr"
for wrapped in xsk_socket__create rte_eth_rx_queue_setup rte_eth_tx_queue_setup rte_mempool_create; do
    nm "$manager" | awk -v s="__wrap_$wrapped" '$3 == s {found=1} END {exit !found}'
done
[[ $(sha256sum <"$manager") != "$(sha256sum <"$build_root/pmd/fixed/upstream/onvm/onvm_mgr/build/onvm_mgr")" ]]
python3 "$script_dir/pmd_build.py" manifest "$build_root" "$variant" >/dev/null
python3 "$script_dir/pmd_build.py" verify "$build_root" "$variant" >/dev/null
sha256sum "$manager" "$root/nf/amma_onvm_l2fwd"
