#!/usr/bin/env bash
set -euo pipefail

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../../.." && pwd)
lock_file="$repo_dir/bench/third_party/versions.lock"
build_root=${OPEN_NETVM_BUILD_ROOT:-"$repo_dir/bench/.build/open_netvm"}
target=x86_64-open-netvm-linuxapp-gcc

if ((EUID == 0)); then
    echo "run setup.sh as the repository user, not root" >&2
    exit 77
fi
# shellcheck source=/dev/null
source "$lock_file"
for tool in git sha256sum gcc make ar python3 sed; do
    command -v "$tool" >/dev/null || {
        echo "missing required existing tool: $tool (setup never installs packages)" >&2
        exit 1
    }
done

mkdir -p "$build_root"
upstream="$build_root/upstream"
if [[ ! -d $upstream/.git ]]; then
    git clone --no-recurse-submodules "$OPEN_NETVM_REPOSITORY" "$upstream"
fi
origin=$(git -C "$upstream" remote get-url origin)
case $origin in
    "$OPEN_NETVM_REPOSITORY"|https://github.com/sdnfv/openNetVM|git@github.com:sdnfv/openNetVM.git) ;;
    *) echo "unexpected OpenNetVM origin: $origin" >&2; exit 1 ;;
esac
[[ -z $(git -C "$upstream" status --porcelain) ]] || {
    echo "refusing dirty upstream OpenNetVM checkout: $upstream" >&2
    exit 1
}
if ! git -C "$upstream" cat-file -e "$OPEN_NETVM_COMMIT^{commit}" 2>/dev/null; then
    git -C "$upstream" fetch origin "$OPEN_NETVM_COMMIT"
fi
if [[ $(git -C "$upstream" rev-parse HEAD) != "$OPEN_NETVM_COMMIT" ]]; then
    git -C "$upstream" checkout --detach "$OPEN_NETVM_COMMIT"
fi
[[ $(git -C "$upstream" rev-parse HEAD) == "$OPEN_NETVM_COMMIT" ]] || exit 1

dpdk="$upstream/dpdk"
if [[ ! -d $dpdk/.git ]]; then
    git clone "$OPEN_NETVM_DPDK_REPOSITORY" "$dpdk"
fi
dpdk_origin=$(git -C "$dpdk" remote get-url origin)
case $dpdk_origin in
    "$OPEN_NETVM_DPDK_REPOSITORY"|https://github.com/DPDK/dpdk|git@github.com:DPDK/dpdk.git) ;;
    *) echo "unexpected DPDK origin: $dpdk_origin" >&2; exit 1 ;;
esac
[[ -z $(git -C "$dpdk" status --porcelain) ]] || {
    echo "refusing dirty upstream DPDK checkout: $dpdk" >&2
    exit 1
}
if ! git -C "$dpdk" cat-file -e "$OPEN_NETVM_DPDK_COMMIT^{commit}" 2>/dev/null; then
    git -C "$dpdk" fetch origin "$OPEN_NETVM_DPDK_COMMIT"
fi
if [[ $(git -C "$dpdk" rev-parse HEAD) != "$OPEN_NETVM_DPDK_COMMIT" ]]; then
    git -C "$dpdk" checkout --detach "$OPEN_NETVM_DPDK_COMMIT"
fi
[[ $(git -C "$dpdk" rev-parse HEAD) == "$OPEN_NETVM_DPDK_COMMIT" ]] || exit 1

config="$dpdk/$target/.config"
if [[ ! -f $config ]]; then
    make -C "$dpdk" config T=x86_64-native-linuxapp-gcc O="$target"
fi
set_config() {
    local key=$1 value=$2
    if grep -qx "${key}=${value}" "$config"; then
        return
    fi
    if grep -q "^${key}=" "$config"; then
        sed -i "s/^${key}=.*/${key}=${value}/" "$config"
    else
        printf '%s=%s\n' "$key" "$value" >>"$config"
    fi
}
set_config CONFIG_RTE_LIBRTE_MLX5_PMD y
set_config CONFIG_RTE_LIBRTE_IFC_PMD n
set_config CONFIG_RTE_BUILD_SHARED_LIB n
set_config CONFIG_RTE_EAL_IGB_UIO n

make -C "$dpdk" O="$target" -j2 EXTRA_CFLAGS=-Wno-error HOST_EXTRA_CFLAGS=-Wno-error
mkdir -p "$script_dir/build"
rss_shim="$script_dir/build/mlx5_rss_compat.o"
gcc -O2 -Werror -I"$dpdk/$target/include" \
    -include "$dpdk/$target/include/rte_config.h" \
    -c "$script_dir/mlx5_rss_compat.c" -o "$rss_shim"
build_args=(RTE_SDK="$dpdk" RTE_TARGET="$target" ONVM_HOME="$upstream" USER_FLAGS=-fcommon)
# Build sequentially: the upstream aggregate Makefile does not express the
# nflib -> manager archive dependency and races under parallel make.
make -C "$upstream/onvm/lib" "${build_args[@]}"
make -C "$upstream/onvm/onvm_nflib" "${build_args[@]}"
make -C "$upstream/onvm/onvm_mgr" "${build_args[@]}" \
    EXTRA_LDFLAGS="--wrap=rte_eth_dev_configure $rss_shim"
make -C "$script_dir" -j2 "${build_args[@]}" REPO_DIR="$repo_dir"

manager="$upstream/onvm/onvm_mgr/build/onvm_mgr"
nf="$script_dir/build/amma_onvm_l2fwd"
[[ -x $manager && -x $nf ]] || { echo "OpenNetVM build artifacts are missing" >&2; exit 1; }
[[ -f $dpdk/$target/lib/librte_pmd_mlx5.a ]] || { echo "mlx5 PMD archive is missing" >&2; exit 1; }
nm "$manager" | grep -F '__wrap_rte_eth_dev_configure' >/dev/null || {
    echo "mlx5 RSS initialization compatibility wrapper is absent" >&2; exit 1;
}
[[ -z $(git -C "$upstream" status --porcelain) ]] || { echo "OpenNetVM tree became dirty" >&2; exit 1; }
[[ -z $(git -C "$dpdk" status --porcelain) ]] || { echo "DPDK tree became dirty" >&2; exit 1; }

python3 - "$build_root/build-manifest.json" "$upstream" "$dpdk" "$target" \
    "$OPEN_NETVM_REPOSITORY" "$OPEN_NETVM_COMMIT" "$OPEN_NETVM_DPDK_REPOSITORY" \
    "$OPEN_NETVM_DPDK_COMMIT" "$config" "$script_dir/mlx5_rss_compat.c" <<'PY_MANIFEST'
import datetime as dt
import hashlib
import json
import pathlib
import subprocess
import sys

(output, upstream, dpdk, target, onvm_repository, onvm_commit,
 dpdk_repository, dpdk_commit, config, rss_shim_source) = sys.argv[1:]

def run(*args):
    return subprocess.run(args, text=True, capture_output=True, check=True).stdout.strip()

config_path = pathlib.Path(config)
config_text = config_path.read_text(encoding="utf-8")
payload = {
    "schema_version": 1,
    "built_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
    "open_netvm": {
        "repository": onvm_repository,
        "commit": onvm_commit,
        "head": run("git", "-C", upstream, "rev-parse", "HEAD"),
        "status_porcelain": run("git", "-C", upstream, "status", "--porcelain"),
    },
    "dpdk": {
        "repository": dpdk_repository,
        "commit": dpdk_commit,
        "head": run("git", "-C", dpdk, "rev-parse", "HEAD"),
        "status_porcelain": run("git", "-C", dpdk, "status", "--porcelain"),
        "target": target,
        "config_sha256": hashlib.sha256(config_path.read_bytes()).hexdigest(),
        "mlx5_pmd": "CONFIG_RTE_LIBRTE_MLX5_PMD=y" in config_text,
    },
    "patch_state": "clean (no upstream source patches)",
    "benchmark_nf_location": "external to upstream checkout",
    "compatibility_shims": [{
        "name": "mlx5_rss_key_length",
        "scope": "rte_eth_dev_configure initialization only",
        "reason": "OpenNetVM supplies a 40-byte RSS key with rss_key_len=0",
        "source_sha256": hashlib.sha256(
            pathlib.Path(rss_shim_source).read_bytes()).hexdigest(),
    }],
    "build_flags": {
        "dpdk": "EXTRA_CFLAGS=-Wno-error HOST_EXTRA_CFLAGS=-Wno-error -j2",
        "open_netvm": ("USER_FLAGS=-fcommon; sequential lib,nflib,manager; "
                       "EXTRA_LDFLAGS=--wrap=rte_eth_dev_configure"),
        "benchmark_nf": "-O3 -fcommon -Wno-error",
    },
    "dependency_installation": False,
}
pathlib.Path(output).write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n",
                                encoding="utf-8")
PY_MANIFEST

echo "Pristine OpenNetVM baseline ready: $manager"
echo "No package, library, kernel, module, or system file was installed."
