#!/usr/bin/env bash
set -euo pipefail
script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../../.." && pwd)
source_root=${ONVM_BASELINE_SOURCE:-"$repo_dir/bench/.build/open_netvm/upstream"}
build_root=${ONVM_AFXDP_BUILD_ROOT:-"$repo_dir/bench/.build/onvm_af_xdp"}
target=x86_64-afxdp-onvm-linuxapp-gcc
onvm_revision=61ce33a4ca6d3d7662bb091bdd8bcfc9a61c792d
dpdk_revision=e2a234488854fdeee267a2aa582aa082fce01d6e
((EUID != 0)) || { echo 'Build as the repository user.' >&2; exit 77; }
for tool in git gcc make pkg-config python3 flock; do command -v "$tool" >/dev/null; done
pkg-config --exists libbpf libelf zlib
# The whole offline build owns the existing lock. Never invoke this script
# while a parent independently holds that lock.
lock_file="$repo_dir/bench/results/.paper-hardware.lock"
mkdir -p "$(dirname "$lock_file")"
[[ -e $lock_file ]] || touch "$lock_file"
# A root acquisition may have created the shared lock. flock on Linux also
# supports an exclusive lock on a read-only descriptor; never replace it.
exec 9<"$lock_file"
flock -n 9 || { echo 'Hardware acquisition is active; wait for a clean build boundary.' >&2; exit 75; }
[[ $(git -C "$source_root" rev-parse HEAD) == "$onvm_revision" ]]
[[ $(git -C "$source_root/dpdk" rev-parse HEAD) == "$dpdk_revision" ]]
mkdir -p "$build_root"
upstream="$build_root/upstream"
if [[ ! -e $upstream/.git ]]; then
    git clone --no-hardlinks --no-recurse-submodules "$source_root" "$upstream"
    git -C "$upstream" remote set-url origin https://github.com/sdnfv/openNetVM.git
fi
[[ $(git -C "$upstream" rev-parse HEAD) == "$onvm_revision" ]]
[[ -z $(git -C "$upstream" status --porcelain) ]]
dpdk="$upstream/dpdk"
if [[ ! -e $dpdk/.git ]]; then
    git clone --no-hardlinks "$source_root/dpdk" "$dpdk"
    git -C "$dpdk" remote set-url origin https://github.com/DPDK/dpdk.git
fi
[[ $(git -C "$dpdk" rev-parse HEAD) == "$dpdk_revision" ]]
[[ -z $(git -C "$dpdk" status --porcelain) ]]
if [[ ! -f $dpdk/$target/.config ]]; then
    make -C "$dpdk" config T=x86_64-native-linuxapp-gcc O="$target"
fi
python3 - "$dpdk/$target/.config" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
values = dict(CONFIG_RTE_LIBRTE_PMD_AF_XDP='y', CONFIG_RTE_LIBRTE_MLX5_PMD='y',
              CONFIG_RTE_LIBRTE_IFC_PMD='n', CONFIG_RTE_BUILD_SHARED_LIB='n',
              CONFIG_RTE_EAL_IGB_UIO='n', CONFIG_RTE_KNI_KMOD='n', CONFIG_RTE_LIBRTE_KNI='n')
original = p.read_text()
lines = original.splitlines()
for key, value in values.items():
    indexes = [i for i, line in enumerate(lines) if line.startswith(key + '=')]
    if len(indexes) > 1:
        raise ValueError('Duplicate SDK configuration key: ' + key)
    if indexes:
        lines[indexes[0]] = key + '=' + value
    else:
        lines.append(key + '=' + value)
updated = '\n'.join(lines) + '\n'
if updated != original:
    p.write_text(updated)
PY
RTE_DEVEL_BUILD=n make -C "$dpdk" O="$target" -j2 EXTRA_CFLAGS=-Wno-error HOST_EXTRA_CFLAGS=-Wno-error
mkdir -p "$script_dir/build"
gcc -O2 -Wall -Wextra -Werror -I"$dpdk/$target/include" \
    -include "$dpdk/$target/include/rte_config.h" \
    -c "$script_dir/initialization.c" -o "$script_dir/build/initialization.o"
arguments=(RTE_SDK="$dpdk" RTE_TARGET="$target" ONVM_HOME="$upstream" USER_FLAGS=-fcommon)
make -C "$upstream/onvm/lib" "${arguments[@]}" O="$upstream/onvm/lib/build"
make -C "$upstream/onvm/onvm_nflib" "${arguments[@]}" O="$upstream/onvm/onvm_nflib/build"
# Pristine ONVM's manager expects archives under RTE_TARGET, although direct
# legacy make writes to build/. Stage only ignored archive files at the
# expected paths; preserve every upstream source and Makefile.
mkdir -p "$upstream/onvm/lib/$target/lib" "$upstream/onvm/onvm_nflib/$target"
cp "$upstream/onvm/lib/build/libonvmhelper.a" "$upstream/onvm/lib/$target/libonvmhelper.a"
cp "$upstream/onvm/lib/build/libonvmhelper.a" "$upstream/onvm/lib/$target/lib/libonvmhelper.a"
cp "$upstream/onvm/onvm_nflib/build/libonvm.a" "$upstream/onvm/onvm_nflib/$target/libonvm.a"
make -C "$upstream/onvm/onvm_mgr" "${arguments[@]}" \
    EXTRA_LDFLAGS="--wrap=rte_eth_dev_configure --wrap=rte_eth_dev_adjust_nb_rx_tx_desc --wrap=rte_eth_rx_queue_setup --wrap=rte_eth_tx_queue_setup --wrap=xsk_socket__create --wrap=xsk_socket__delete --wrap=rte_mempool_create $script_dir/build/initialization.o"
make -C "$repo_dir/bench/baselines/open_netvm" "${arguments[@]}" REPO_DIR="$repo_dir"
manager="$upstream/onvm/onvm_mgr/build/onvm_mgr"
[[ -f $dpdk/$target/lib/librte_pmd_af_xdp.a && -x $manager ]]
nm "$manager" | awk '$3 == "__wrap_xsk_socket__create" {found=1} END {exit !found}'
for wrapped in rte_eth_rx_queue_setup rte_eth_tx_queue_setup rte_mempool_create; do
    nm "$manager" | awk -v s="__wrap_$wrapped" '$3 == s {found=1} END {exit !found}'
done
[[ -z $(git -C "$upstream" status --porcelain) ]]
[[ -z $(git -C "$dpdk" status --porcelain) ]]
bash "$script_dir/test_initialization.sh"
python3 - "$build_root/build-manifest.json" "$upstream" "$dpdk" "$target" "$script_dir/initialization.c" "$manager" "$repo_dir/bench/baselines/open_netvm/build/amma_onvm_l2fwd" <<'PY'
from datetime import datetime, timezone
import hashlib, json
from pathlib import Path
import subprocess, sys
output, upstream, sdk, target, adapter, manager, nf = sys.argv[1:]
revision = lambda p: subprocess.check_output(['git', '-C', p, 'rev-parse', 'HEAD'], text=True).strip()
sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
result = {'built_utc': datetime.now(timezone.utc).isoformat(), 'onvm_revision': revision(upstream),
          'dpdk_revision': revision(sdk), 'target': target,
          'sdk_config_sha256': sha(Path(sdk) / target / '.config'),
          'manager_sha256': sha(manager), 'nf_sha256': sha(nf), 'initialization_adapter_sha256': sha(adapter),
          'upstream_source_patches': [], 'installed_system_packages': False,
          'adapter_scope': 'Single-queue RSS and descriptor initialization, force/query NIC XSK zero-copy, setup/teardown socket health only. PMD packet path unchanged.',
          'adapter_unit_tests': 'passed against pinned SDK headers; mocked sockets only',
          'qualification_status': 'not_run', 'runtime_requirements': 'Primary uses --no-pci and net_af_xdp0 vdev; NFs are separate secondary processes.'}
Path(output).write_text(json.dumps(result, indent=2) + '\n')
PY
echo "AF_XDP PMD baseline built; hardware qualification is still required: $manager"
