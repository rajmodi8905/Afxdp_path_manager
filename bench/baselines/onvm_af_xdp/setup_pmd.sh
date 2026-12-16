#!/usr/bin/env bash
# Opt-in experiment-E2 build: the baseline's pinned DPDK 20.05 with the AF_XDP
# PMD TX patches (dpdk-20.05-af_xdp-tx-*.patch), in its own directory
# <build root>/pmd/<variant>. It reads the stock setup.sh build and never
# modifies it. Only the manager is rebuilt; ONVM NFs never call the PMD's TX
# routine, so the stock NF binary is reused. Select the result at run time
# with BENCH_ONVM_AFXDP_PMD=<variant> (README.md).
#
#   bash bench/baselines/onvm_af_xdp/setup_pmd.sh fixed|fixed-counters|fixed-txpath
set -euo pipefail
script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../../.." && pwd)
variant=${1:-}
case $variant in
    fixed|fixed-counters|fixed-txpath) ;;
    stock) echo 'The stock build is made by setup.sh.' >&2; exit 64 ;;
    *) echo 'usage: setup_pmd.sh fixed|fixed-counters|fixed-txpath' >&2; exit 64 ;;
esac
build_root=${ONVM_AFXDP_BUILD_ROOT:-"$repo_dir/bench/.build/onvm_af_xdp"}
target=x86_64-afxdp-onvm-linuxapp-gcc
onvm_revision=61ce33a4ca6d3d7662bb091bdd8bcfc9a61c792d
dpdk_revision=e2a234488854fdeee267a2aa582aa082fce01d6e
pmd_source=drivers/net/af_xdp/rte_eth_af_xdp.c
stock_upstream="$build_root/upstream"
stock_dpdk="$stock_upstream/dpdk"
nf="$repo_dir/bench/baselines/open_netvm/build/amma_onvm_l2fwd"
for required in "$build_root/build-manifest.json" "$stock_upstream/onvm/onvm_mgr/build/onvm_mgr" \
                "$stock_dpdk/$target/.config" "$nf"; do
    [[ -f $required ]] || { echo "Stock baseline build incomplete ($required); run setup.sh first." >&2; exit 66; }
done
((EUID != 0)) || { echo 'Build as the repository user.' >&2; exit 77; }
for tool in git gcc make pkg-config python3 flock patch nm cmp sha256sum; do command -v "$tool" >/dev/null; done
pkg-config --exists libbpf libelf zlib
# Same exclusive hardware lock as setup.sh; never run while a parent holds it.
lock_file="$repo_dir/bench/results/.paper-hardware.lock"
[[ -e $lock_file ]] || touch "$lock_file"
exec 9<"$lock_file"
flock -n 9 || { echo 'Hardware acquisition is active; wait for a clean build boundary.' >&2; exit 75; }
[[ $(git -C "$stock_upstream" rev-parse HEAD) == "$onvm_revision" && -z $(git -C "$stock_upstream" status --porcelain) ]]
[[ $(git -C "$stock_dpdk" rev-parse HEAD) == "$dpdk_revision" && -z $(git -C "$stock_dpdk" status --porcelain) ]]
patches=()
while IFS= read -r line; do patches+=("$line"); done < <(python3 "$script_dir/pmd_build.py" patches "$variant")
cflags=$(python3 "$script_dir/pmd_build.py" cflags "$variant")
((${#patches[@]} > 0))

variant_root="$build_root/pmd/$variant"
upstream="$variant_root/upstream"
dpdk="$upstream/dpdk"
mkdir -p "$variant_root/build"
if [[ ! -e $upstream/.git ]]; then
    git clone --no-hardlinks --no-recurse-submodules "$stock_upstream" "$upstream"
    git -C "$upstream" remote set-url origin https://github.com/sdnfv/openNetVM.git
fi
[[ $(git -C "$upstream" rev-parse HEAD) == "$onvm_revision" ]]
if [[ ! -e $dpdk/.git ]]; then
    git clone --no-hardlinks "$stock_dpdk" "$dpdk"
    git -C "$dpdk" remote set-url origin https://github.com/DPDK/dpdk.git
fi
[[ $(git -C "$dpdk" rev-parse HEAD) == "$dpdk_revision" ]]
# The patched PMD source this variant must have: the pinned file plus the patches.
expected_tree=$(mktemp -d)
trap 'rm -rf "$expected_tree"' EXIT
mkdir -p "$expected_tree/$(dirname "$pmd_source")"
git -C "$dpdk" show "HEAD:$pmd_source" >"$expected_tree/$pmd_source"
for file in "${patches[@]}"; do
    patch -d "$expected_tree" -p1 --batch --forward --no-backup-if-mismatch --quiet <"$file"
done
expected=$(sha256sum "$expected_tree/$pmd_source" | cut -d' ' -f1)
status=$(git -C "$dpdk" status --porcelain)
if [[ -n $status ]]; then
    # Only this variant's own earlier patching may be present; restore it.
    [[ $status == " M $pmd_source" ]] || { echo "Unexpected changes in $dpdk:" >&2; echo "$status" >&2; exit 65; }
    [[ $(sha256sum "$dpdk/$pmd_source" | cut -d' ' -f1) == "$expected" ]] || git -C "$dpdk" checkout -- "$pmd_source"
fi
if [[ -z $(git -C "$dpdk" status --porcelain) ]]; then
    for file in "${patches[@]}"; do
        patch -d "$dpdk" -p1 --batch --forward --no-backup-if-mismatch --dry-run <"$file" >/dev/null
        patch -d "$dpdk" -p1 --batch --forward --no-backup-if-mismatch <"$file"
    done
fi
[[ $(git -C "$dpdk" status --porcelain) == " M $pmd_source" ]]
[[ $(sha256sum "$dpdk/$pmd_source" | cut -d' ' -f1) == "$expected" ]]
# Exactly the stock SDK configuration.
if [[ ! -f $dpdk/$target/.config ]]; then
    make -C "$dpdk" config T=x86_64-native-linuxapp-gcc O="$target"
fi
cmp -s "$stock_dpdk/$target/.config" "$dpdk/$target/.config" || cp "$stock_dpdk/$target/.config" "$dpdk/$target/.config"
cmp "$stock_dpdk/$target/.config" "$dpdk/$target/.config"
RTE_DEVEL_BUILD=n make -C "$dpdk" O="$target" -j2 EXTRA_CFLAGS="-Wno-error${cflags:+ $cflags}" HOST_EXTRA_CFLAGS=-Wno-error
gcc -O2 -Wall -Wextra -Werror -I"$dpdk/$target/include" \
    -include "$dpdk/$target/include/rte_config.h" \
    -c "$script_dir/initialization.c" -o "$variant_root/build/initialization.o"
arguments=(RTE_SDK="$dpdk" RTE_TARGET="$target" ONVM_HOME="$upstream" USER_FLAGS=-fcommon)
make -C "$upstream/onvm/lib" "${arguments[@]}" O="$upstream/onvm/lib/build"
make -C "$upstream/onvm/onvm_nflib" "${arguments[@]}" O="$upstream/onvm/onvm_nflib/build"
mkdir -p "$upstream/onvm/lib/$target/lib" "$upstream/onvm/onvm_nflib/$target"
cp "$upstream/onvm/lib/build/libonvmhelper.a" "$upstream/onvm/lib/$target/libonvmhelper.a"
cp "$upstream/onvm/lib/build/libonvmhelper.a" "$upstream/onvm/lib/$target/lib/libonvmhelper.a"
cp "$upstream/onvm/onvm_nflib/build/libonvm.a" "$upstream/onvm/onvm_nflib/$target/libonvm.a"
make -C "$upstream/onvm/onvm_mgr" "${arguments[@]}" \
    EXTRA_LDFLAGS="--wrap=rte_eth_dev_configure --wrap=rte_eth_dev_adjust_nb_rx_tx_desc --wrap=rte_eth_rx_queue_setup --wrap=rte_eth_tx_queue_setup --wrap=xsk_socket__create --wrap=xsk_socket__delete --wrap=rte_mempool_create $variant_root/build/initialization.o"
manager="$upstream/onvm/onvm_mgr/build/onvm_mgr"
[[ -f $dpdk/$target/lib/librte_pmd_af_xdp.a && -x $manager ]]
nm "$manager" | awk '$3 == "__wrap_xsk_socket__create" {found=1} END {exit !found}'
for wrapped in rte_eth_rx_queue_setup rte_eth_tx_queue_setup rte_mempool_create; do
    nm "$manager" | awk -v s="__wrap_$wrapped" '$3 == s {found=1} END {exit !found}'
done
# The TX counters are compiled in exactly when this variant asks for them.
for marker in af_xdp_pmd_tx_diag af_xdp_pmd_tx_path; do
    diag=$(LC_ALL=C grep -ac "$marker" "$manager" || true)
    case $variant:$marker in
        fixed-counters:af_xdp_pmd_tx_diag|fixed-txpath:af_xdp_pmd_tx_path) ((diag > 0)) ;;
        *) ((diag == 0)) ;;
    esac
done
[[ -z $(git -C "$upstream" status --porcelain --ignore-submodules=dirty) ]]
[[ $(git -C "$dpdk" status --porcelain) == " M $pmd_source" ]]
ONVM_AFXDP_BUILD_ROOT="$variant_root" bash "$script_dir/test_initialization.sh"
python3 "$script_dir/pmd_build.py" manifest "$build_root" "$variant" >/dev/null
python3 "$script_dir/pmd_build.py" verify "$build_root" "$variant" >/dev/null
echo "E2 PMD build '$variant' ready: $manager (select with BENCH_ONVM_AFXDP_PMD=$variant)"
