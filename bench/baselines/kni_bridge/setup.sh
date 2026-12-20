#!/usr/bin/env bash
set -euo pipefail

if [[ ${EUID} -eq 0 ]]; then
    echo "Run setup as the normal repository user, not root." >&2
    exit 77
fi

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../../.." && pwd)
dpdk_dir="$repo_dir/dpdk"
build_root="$repo_dir/bench/.build/kni_bridge"
source_pin=e2a234488854fdeee267a2aa582aa082fce01d6e
patch_file="$script_dir/kni_compat/linux-5.9-6.8.patch"

[[ $(git -C "$dpdk_dir" status --porcelain) == "" ]] || {
    echo "refusing dirty DPDK source tree" >&2
    exit 1
}
git -C "$dpdk_dir" cat-file -e "$source_pin^{commit}"
git -C "$dpdk_dir" diff --quiet "$source_pin"..HEAD -- \
    kernel/linux/kni lib/librte_kni lib/librte_eal/common/include/rte_kni_common.h || {
    echo "repository KNI sources differ from the pinned DPDK 20.05 source" >&2
    exit 1
}
mkdir -p "$build_root/source"
git -C "$dpdk_dir" archive "$source_pin" kernel/linux/kni |
    tar -x -C "$build_root/source" --overwrite
patch --batch --forward -d "$build_root/source" -p1 <"$patch_file"
exec "$script_dir/build_kni.sh"
