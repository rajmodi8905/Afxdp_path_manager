#!/usr/bin/env bash
set -euo pipefail

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../../.." && pwd)
lock_file="$repo_dir/bench/third_party/versions.lock"
patch_file="$script_dir/flash-benchmark.patch"
fix_file="$script_dir/afxdp-us-fixes.patch"
# Patched AF_XDP-US build (NOT vanilla FLASH): benchmark patch + app-level fixes
# to examples/unit-tests/userspace-chain.c only. Library and kernel untouched.
build_root=${FLASH_US_BUILD_ROOT:-"$repo_dir/bench/.build/flash_afxdp_us"}

if ((EUID == 0)); then
    echo "run setup.sh as the repository user, not root" >&2
    exit 77
fi

# shellcheck source=/dev/null
source "$lock_file"
for tool in git sha256sum gcc ar meson ninja pkg-config python3; do
    command -v "$tool" >/dev/null || {
        echo "missing required existing tool: $tool (setup never installs packages)" >&2
        exit 1
    }
done

actual_patch_sha=$(sha256sum "$patch_file" | awk '{print $1}')
[[ $actual_patch_sha == "$FLASH_PATCH_SHA256" ]] || {
    echo "FLASH patch checksum mismatch" >&2
    exit 1
}
[[ $(sha256sum "$fix_file" | awk '{print $1}') == "$FLASH_US_FIX_PATCH_SHA256" ]] || {
    echo "AF_XDP-US fix patch checksum mismatch" >&2
    exit 1
}

mkdir -p "$build_root"
if [[ -n ${FLASH_SOURCE_DIR:-} ]]; then
    upstream=$(realpath "$FLASH_SOURCE_DIR")
    [[ -d $upstream/.git ]] || { echo "FLASH_SOURCE_DIR is not a git checkout" >&2; exit 1; }
else
    upstream="$build_root/upstream"
    if [[ ! -d $upstream/.git ]]; then
        git clone "$FLASH_REPOSITORY" "$upstream"
    fi
fi

origin=$(git -C "$upstream" remote get-url origin)
case $origin in
    "$FLASH_REPOSITORY"|https://github.com/networkedsystemsIITB/flash|git@github.com:networkedsystemsIITB/flash.git) ;;
    *) echo "unexpected FLASH origin: $origin" >&2; exit 1 ;;
esac
if ! git -C "$upstream" cat-file -e "$FLASH_COMMIT^{commit}" 2>/dev/null; then
    git -C "$upstream" fetch origin "$FLASH_COMMIT"
fi
[[ $(git -C "$upstream" rev-parse "$FLASH_COMMIT^{commit}") == "$FLASH_COMMIT" ]] || {
    echo "pinned FLASH commit did not resolve exactly" >&2
    exit 1
}
[[ -z $(git -C "$upstream" status --porcelain) ]] || {
    echo "refusing dirty upstream FLASH checkout: $upstream" >&2
    exit 1
}

tag="${FLASH_COMMIT:0:12}-${FLASH_PATCH_SHA256:0:12}-us-${FLASH_US_FIX_PATCH_SHA256:0:12}"
worktree="$build_root/worktrees/$tag"
if [[ ! -e $worktree/.git ]]; then
    mkdir -p "$build_root/worktrees"
    git -C "$upstream" worktree add --detach "$worktree" "$FLASH_COMMIT"
    git -C "$worktree" apply --check "$patch_file"
    git -C "$worktree" apply "$patch_file"
    git -C "$worktree" apply --check "$fix_file"
    git -C "$worktree" apply "$fix_file"
else
    [[ $(git -C "$worktree" rev-parse HEAD) == "$FLASH_COMMIT" ]] || {
        echo "existing FLASH worktree is at the wrong commit" >&2
        exit 1
    }
    comparison=$(mktemp)
    trap 'rm -f "$comparison"' EXIT
    # The benchmark patch never touches userspace-chain.c: the rest of the tree
    # must equal it byte for byte, and the fix patch must reverse cleanly.
    git -C "$worktree" diff --binary -- . ':!examples/unit-tests/userspace-chain.c' >"$comparison"
    cmp -s "$comparison" "$patch_file" || {
        echo "existing FLASH worktree differs from the pinned benchmark patch" >&2
        exit 1
    }
    git -C "$worktree" apply --reverse --check "$fix_file" || {
        echo "existing FLASH worktree lacks the exact AF_XDP-US fix patch" >&2
        exit 1
    }
fi

compat="$build_root/compat/$tag"
mkdir -p "$compat/include/cjson" "$compat/include" "$compat/lib"
cp "$repo_dir/onvm/lib/cJSON.h" "$compat/include/cjson/cJSON.h"
cp "$repo_dir/bench/common/bench_packet.h" "$compat/include/bench_packet.h"
gcc -O2 -fPIC -I"$compat/include/cjson" -c "$repo_dir/onvm/lib/cJSON.c" -o "$compat/cJSON.o"
ar rcs "$compat/lib/libcjson.a" "$compat/cJSON.o"

build="$worktree/build-bench"
meson_args=(
    --buildtype=release
    -Ddefault_library=shared
    -Denable_rust=false
    -Denable_mtcp=false
    -Dwrap_mode=nodownload
    -Dc_args="-I$compat/include"
    -Dc_link_args="-L$compat/lib"
)
if [[ -d $build/meson-private ]]; then
    meson setup --reconfigure "$build" "$worktree" "${meson_args[@]}"
else
    meson setup "$build" "$worktree" "${meson_args[@]}"
fi
meson compile -C "$build" monitor userspace-chain

ln -sfn "$build" "$build_root/current"
python3 - "$build_root/build-manifest.json" "$FLASH_REPOSITORY" "$FLASH_COMMIT" \
    "$FLASH_PATCH_SHA256" "$worktree" "$build" "$FLASH_US_FIX_PATCH_SHA256" <<'PY'
import datetime as dt
import json
import pathlib
import subprocess
import sys

output, repository, commit, patch_sha, worktree, build, fix_sha = sys.argv[1:]
payload = {
    "schema_version": 1,
    "built_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
    "repository": repository,
    "commit": commit,
    "patch_sha256": patch_sha,
    "afxdp_us_fix_patch_sha256": fix_sha,
    "vanilla_flash": False,
    "worktree": worktree,
    "build_directory": build,
    "build_type": "release",
    "rust_enabled": False,
    "mtcp_enabled": False,
    "dependency_installation": False,
    "tools": {
        name: subprocess.run([name, "--version"], text=True, capture_output=True,
                             check=False).stdout.splitlines()[0]
        for name in ("gcc", "meson", "ninja")
    },
}
pathlib.Path(output).write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n",
                                encoding="utf-8")
PY

echo "Patched FLASH AF_XDP-US build ready (not vanilla FLASH): $build"
echo "No package, library, kernel, module, or system file was installed."
