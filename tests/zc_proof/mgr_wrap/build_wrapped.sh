#!/bin/bash
# Build a throwaway copy of the repo whose combined manager uses a pinned-extbuf
# ONVM packet pool (see zc_pool_wrap.c). The source repo is not modified.
# usage: build_wrapped.sh <source repo> <copy dir>
set -euo pipefail
src=$1 dst=$2 here=$(cd "$(dirname "$0")" && pwd)
rm -rf "$dst"; mkdir -p "$dst"
git -C "$src" archive HEAD | tar -x -C "$dst"
rmdir "$dst/dpdk" 2>/dev/null || true; ln -s "$src/dpdk" "$dst/dpdk"
cp "$here/zc_pool_wrap.c" "$dst/onvm/onvm_mgr/"
mk=$dst/onvm/onvm_mgr/Makefile
# test-only edits to the copy's manager build
awk '{print} /^SRCS-y := main.c afxdp\// && !done {print "SRCS-y += zc_pool_wrap.c"; print "CFLAGS += -DALLOW_EXPERIMENTAL_API"; print "LDFLAGS += --wrap=rte_pktmbuf_pool_create"; done=1}' "$mk" > "$mk.new" && mv "$mk.new" "$mk"
[[ $(grep -c zc_pool_wrap "$mk") -eq 1 ]] || { echo "Makefile patch failed" >&2; exit 1; }
# room for the 128 MiB frame-backed pool on top of the normal DPDK memory
sed -i 's|^#define AFXDP_DPDK_SOCKET_MEM_MB .*|#define AFXDP_DPDK_SOCKET_MEM_MB     384|' "$dst/onvm/onvm_mgr/afxdp/onvm_afxdp_config.h"
sed -i 's|^AFXDP_HUGEPAGES_2M=.*|AFXDP_HUGEPAGES_2M=768|' "$dst/config/paper-combined.env"
cd "$dst"
export RTE_SDK=$PWD/dpdk RTE_TARGET=x86_64-native-linuxapp-gcc ONVM_HOME=$PWD
make -C onvm/onvm_mgr/afxdp clean all >/dev/null 2>&1
make -e -C onvm/lib -j4 CONFIG_RTE_LIBRTE_MLX5_PMD=n >/dev/null
make -e -C onvm/onvm_nflib -j4 CONFIG_RTE_LIBRTE_MLX5_PMD=n >/dev/null
make -e -C examples/simple_forward -j4 CONFIG_RTE_LIBRTE_MLX5_PMD=n >/dev/null
make -e -C examples/bridge -j4 CONFIG_RTE_LIBRTE_MLX5_PMD=n >/dev/null
make -e -C onvm/onvm_mgr -j4 MODE=COMBINED CONFIG_RTE_LIBRTE_MLX5_PMD=n >/dev/null
nm onvm/onvm_mgr/build/onvm_mgr_combined | grep -q __wrap_rte_pktmbuf_pool_create && echo "built: wrapped manager at $dst"
