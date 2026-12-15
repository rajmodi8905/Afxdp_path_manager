#!/usr/bin/env bash
set -euo pipefail

if [[ ${EUID} -eq 0 ]]; then
    echo "Build as the normal repository user, not root." >&2
    exit 77
fi

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../../.." && pwd)
build_root="$repo_dir/bench/.build/kni_bridge"
source_dir="$build_root/source"
module_dir="$source_dir/kernel/linux/kni"
kernel_release=${KERNEL_RELEASE:-$(uname -r)}
kernel_build="/lib/modules/$kernel_release/build"
rte_sdk="$repo_dir/dpdk"
rte_target=x86_64-native-linuxapp-gcc

[[ -f $module_dir/Kbuild ]] || {
    echo "missing patched KNI source; run setup.sh first" >&2
    exit 66
}
[[ -f $kernel_build/Makefile ]] || {
    echo "kernel headers unavailable at $kernel_build; installation is not attempted" >&2
    exit 69
}
[[ -f $rte_sdk/$rte_target/include/rte_kni_common.h ]] || {
    echo "DPDK KNI headers are unavailable; installation is not attempted" >&2
    exit 69
}

module_cflags="-I$module_dir -I$rte_sdk/$rte_target/include"
module_cflags+=" -include $rte_sdk/$rte_target/include/rte_config.h -Wall -Werror"
make -C "$kernel_build" M="$module_dir" src="$module_dir" \
    MODULE_CFLAGS="$module_cflags" clean
make -C "$kernel_build" M="$module_dir" src="$module_dir" \
    MODULE_CFLAGS="$module_cflags" modules
make -e -C "$script_dir/kni_compat" clean \
    RTE_SDK="$rte_sdk" RTE_TARGET="$rte_target" \
    CONFIG_RTE_LIBRTE_MLX5_PMD=n
make -e -C "$script_dir/kni_compat" -j2 \
    RTE_SDK="$rte_sdk" RTE_TARGET="$rte_target" \
    CONFIG_RTE_LIBRTE_MLX5_PMD=n

module="$module_dir/rte_kni.ko"
app="$script_dir/kni_compat/build/kni_smoke"
[[ -r $module && -x $app ]] || {
    echo "KNI build artifacts are incomplete" >&2
    exit 1
}
python3 "$script_dir/manifest.py" --output "$build_root/build-manifest.json" \
    --source-sha e2a234488854fdeee267a2aa582aa082fce01d6e \
    --module "$module" --app "$app" \
    --patch "$script_dir/kni_compat/linux-5.9-6.8.patch"
echo "KNI compatibility build PASS: $build_root"
