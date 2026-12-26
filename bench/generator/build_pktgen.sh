#!/usr/bin/env bash
set -euo pipefail

repo_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
dpdk_dir="$repo_dir/dpdk"
pktgen_dir="$repo_dir/tools/Pktgen/pktgen-dpdk"
target=${GENERATOR_RTE_TARGET:-x86_64-generator-linuxapp-gcc}
manager_target="$dpdk_dir/x86_64-native-linuxapp-gcc"
build_dir="$dpdk_dir/$target"
jobs=${JOBS:-$(nproc)}
compat_cflags=${GENERATOR_COMPAT_CFLAGS:--Wno-error}
manifest_dir="$repo_dir/bench/.build"
manifest="$manifest_dir/generator-build.json"
dpdk_only=${GENERATOR_DPDK_ONLY:-0}
[[ $dpdk_only == 0 || $dpdk_only == 1 ]] || {
    echo "GENERATOR_DPDK_ONLY must be 0 or 1" >&2; exit 64;
}

for command in make gcc pkg-config sha256sum git python3; do
    command -v "$command" >/dev/null || {
        echo "missing required build command: $command (installation is not attempted)" >&2
        exit 69
    }
done
pkg-config --exists libibverbs libmlx5 || {
    echo "mlx5 development files are unavailable; installation is not attempted" >&2
    exit 69
}

manager_config_hash=missing
if [[ -f $manager_target/.config ]]; then
    manager_config_hash=$(sha256sum "$manager_target/.config" | awk '{print $1}')
fi

if [[ ! -f $build_dir/.config ]]; then
    make -C "$dpdk_dir" config T=x86_64-native-linuxapp-gcc O="$target"
fi
python3 - "$build_dir/.config" <<'PY'
import pathlib
import sys

path = pathlib.Path(sys.argv[1])
text = path.read_text(encoding="utf-8")
original = text
required = {
    "CONFIG_RTE_LIBRTE_MLX5_PMD": "y",
    "CONFIG_RTE_LIBRTE_IFC_PMD": "n",
    "CONFIG_RTE_BUILD_SHARED_LIB": "n",
    "CONFIG_RTE_EAL_IGB_UIO": "n",
}
for key, value in required.items():
    lines = text.splitlines()
    replacement = f"{key}={value}"
    for index, line in enumerate(lines):
        if line.startswith(f"{key}="):
            lines[index] = replacement
            break
    else:
        lines.append(replacement)
    text = "\n".join(lines) + "\n"
if text != original:
    path.write_text(text, encoding="utf-8")
PY

make -C "$dpdk_dir" O="$target" -j"$jobs" \
    EXTRA_CFLAGS="$compat_cflags" HOST_EXTRA_CFLAGS="$compat_cflags"
grep -qx 'CONFIG_RTE_LIBRTE_MLX5_PMD=y' "$build_dir/.config"
manager_after=missing
if [[ -f $manager_target/.config ]]; then
    manager_after=$(sha256sum "$manager_target/.config" | awk '{print $1}')
fi
[[ $manager_config_hash == "$manager_after" ]] || {
    echo "manager DPDK target changed during generator build" >&2
    exit 1
}
if [[ $dpdk_only == 1 ]]; then
    echo "isolated mlx5 DPDK build: $build_dir"
    exit 0
fi

[[ -d $pktgen_dir/.git || -f $pktgen_dir/.git ]] || { echo "Pktgen submodule missing" >&2; exit 66; }
lua_module=
for candidate in lua-5.3 lua5.3 lua; do
    if pkg-config --exists "$candidate"; then lua_module=$candidate; break; fi
done
[[ -n $lua_module ]] || {
    echo "Lua development headers required by pinned Pktgen are unavailable; installation is not attempted" >&2
    exit 69
}

make -C "$pktgen_dir" -j"$jobs" RTE_SDK="$dpdk_dir" RTE_TARGET="$target" \
    EXTRA_CFLAGS="$compat_cflags"

binary="$pktgen_dir/app/$target/pktgen"
[[ -x $binary ]] || { echo "Pktgen binary not found at $binary" >&2; exit 1; }
grep -qx 'CONFIG_RTE_LIBRTE_MLX5_PMD=y' "$build_dir/.config"

manager_after=missing
if [[ -f $manager_target/.config ]]; then
    manager_after=$(sha256sum "$manager_target/.config" | awk '{print $1}')
fi
[[ $manager_config_hash == "$manager_after" ]] || {
    echo "manager DPDK target changed during generator build" >&2
    exit 1
}

mkdir -p "$manifest_dir"
python3 - "$manifest" "$binary" "$target" "$manager_config_hash" \
    "$(git -C "$dpdk_dir" rev-parse HEAD)" \
    "$(git -C "$pktgen_dir" rev-parse HEAD)" <<'PY'
import datetime
import json
import pathlib
import sys

output, binary, target, manager_hash, dpdk_sha, pktgen_sha = sys.argv[1:]
payload = {
    "built_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    "binary": binary,
    "target": target,
    "mlx5_pmd": True,
    "manager_target_config_sha256": manager_hash,
    "dpdk_sha": dpdk_sha,
    "pktgen_sha": pktgen_sha,
}
pathlib.Path(output).write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n",
                                encoding="utf-8")
PY
echo "isolated mlx5 Pktgen build: $binary"
echo "build manifest: $manifest"
