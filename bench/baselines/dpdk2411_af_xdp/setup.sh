#!/usr/bin/env bash
# Build DPDK 24.11 LTS (testpmd + l2fwd, net_af_xdp PMD) as the repository user.
# Never installs packages, never needs root. A missing dependency is reported
# and the script stops (exit 1) without trying alternatives.
set -euo pipefail

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=versions.lock
source "$script_dir/versions.lock"
root=${DPDK2411_ROOT:-"$HOME/xpm-next/p6-references"}
jobs=${DPDK2411_JOBS:-2}
prefix="$root/dpdk-24.11"
source_dir="$root/src/dpdk-stable-$DPDK2411_VERSION"
tarball="$root/dl/dpdk-$DPDK2411_VERSION.tar.xz"
build="$prefix/build"

if ((EUID == 0)); then echo "run setup.sh as the repository user, not root" >&2; exit 77; fi

missing=()
for tool in curl md5sum sha256sum tar xz meson ninja pkg-config python3 gcc git; do
    command -v "$tool" >/dev/null || missing+=("tool:$tool")
done
python3 -c 'import elftools' 2>/dev/null || missing+=("python3:pyelftools")
pkg-config --atleast-version=1.2.2 libxdp 2>/dev/null || missing+=("libxdp>=1.2.2 (pkg-config)")
pkg-config --exists libbpf 2>/dev/null || missing+=("libbpf (pkg-config)")
pkg-config --exists numa 2>/dev/null || [[ -e /usr/include/numa.h ]] || missing+=("libnuma headers")
xdp_inc=$(pkg-config --variable=includedir libxdp 2>/dev/null || true)
[[ -e ${xdp_inc:-/nonexistent}/xdp/xsk.h || -e /usr/include/xdp/xsk.h ]] || missing+=("xdp/xsk.h")
[[ -e /usr/include/linux/if_xdp.h ]] || missing+=("linux/if_xdp.h")
# The libbpf headers on the include path must match the libbpf library that
# meson links against: DPDK's compat.h picks the pre-1.0 or 1.x API from link
# probes, and a 1.x header over a 0.x library fails to compile (amma, 2026-12-16).
bpf_header_major=$(awk '/define LIBBPF_MAJOR_VERSION/{print $3}' "$(pkg-config --variable=includedir libbpf 2>/dev/null || echo /usr/include)/bpf/libbpf_version.h" 2>/dev/null || true)
bpf_lib_major=$(pkg-config --modversion libbpf 2>/dev/null | cut -d. -f1)
if [[ -n $bpf_header_major && -n $bpf_lib_major && $bpf_header_major != "$bpf_lib_major" ]]; then
    missing+=("consistent libbpf: headers ${bpf_header_major}.x vs library $(pkg-config --modversion libbpf)")
fi
if ((${#missing[@]})); then
    printf 'missing build dependency: %s\n' "${missing[@]}" >&2
    echo "setup never installs packages; record the blocker and stop" >&2
    exit 1
fi

mkdir -p "$root/dl" "$root/src" "$prefix"
[[ -f $tarball ]] || curl -sSfL -o "$tarball" "$DPDK2411_URL"
[[ $(md5sum "$tarball" | awk '{print $1}') == "$DPDK2411_MD5_PUBLISHED" ]] || {
    echo "tarball MD5 differs from the value published on core.dpdk.org/download" >&2; exit 1; }
[[ $(sha256sum "$tarball" | awk '{print $1}') == "$DPDK2411_SHA256" ]] || {
    echo "tarball SHA-256 differs from the pinned value" >&2; exit 1; }
[[ -d $source_dir ]] || tar -C "$root/src" -xJf "$tarball"

# Independent check: the release tree must equal the signed-off stable tag.
if [[ ${DPDK2411_VERIFY_TAG:-1} == 1 ]]; then
    tagcheck="$root/src/tagcheck-v$DPDK2411_VERSION"
    [[ -d $tagcheck/.git ]] || git clone -q --depth 1 --branch "v$DPDK2411_VERSION" \
        "$DPDK2411_GIT" "$tagcheck" 2>/dev/null
    [[ $(git -C "$tagcheck" rev-parse "v$DPDK2411_VERSION^{commit}") == "$DPDK2411_TAG_COMMIT" ]] || {
        echo "stable tag does not resolve to the pinned commit" >&2; exit 1; }
    diff -rq --exclude=.git "$tagcheck" "$source_dir" >/dev/null || {
        echo "release tarball tree differs from the git tag" >&2; exit 1; }
fi

meson_args=(
    --prefix="$prefix/install" --buildtype=release --default-library=shared
    -Dcpu_instruction_set=native -Dtests=false -Denable_docs=false
    -Denable_apps=test-pmd -Dexamples=l2fwd
    -Denable_drivers=bus/vdev,mempool/ring,net/af_xdp
)
if [[ -d $build/meson-private ]]; then
    meson setup --reconfigure "$build" "$source_dir" "${meson_args[@]}"
else
    meson setup "$build" "$source_dir" "${meson_args[@]}"
fi
nice -n 19 ninja -C "$build" -j "$jobs"
ninja -C "$build" install >/dev/null

testpmd="$prefix/install/bin/dpdk-testpmd"
l2fwd="$build/examples/dpdk-l2fwd"
pmd=$(find "$prefix/install" -name 'librte_net_af_xdp.so.*' -type f | head -1)
[[ -x $testpmd && -n $pmd ]] || { echo "testpmd or net_af_xdp PMD missing after build" >&2; exit 1; }
python3 - "$prefix/build-manifest.json" "$DPDK2411_VERSION" "$DPDK2411_TAG_COMMIT" \
    "$DPDK2411_SHA256" "$testpmd" "$l2fwd" "$pmd" "$build" <<'PY'
import datetime as dt, hashlib, json, pathlib, re, subprocess, sys
out, version, commit, sha, testpmd, l2fwd, pmd, build = sys.argv[1:]
digest = lambda p: hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest() if pathlib.Path(p).exists() else None
log = pathlib.Path(build, 'meson-logs/meson-log.txt').read_text(errors='replace')
cflags = sorted(set(re.findall(r'-DRTE_NET_AF_XDP_[A-Z_]+|-DETH_AF_XDP_UPDATE_XSKMAP', log)))
ver = lambda *a: subprocess.run(a, text=True, capture_output=True).stdout.strip().splitlines()[0]
payload = {
    'schema_version': 1, 'built_at_utc': dt.datetime.now(dt.timezone.utc).isoformat(),
    'dpdk_version': version, 'stable_tag_commit': commit, 'tarball_sha256': sha,
    'binaries': {'dpdk-testpmd': digest(testpmd), 'dpdk-l2fwd': digest(l2fwd),
                 'librte_net_af_xdp': digest(pmd)},
    'paths': {'testpmd': testpmd, 'l2fwd': l2fwd, 'pmd': pmd},
    'af_xdp_feature_flags_seen_in_meson_log': cflags,
    'libxdp': ver('pkg-config', '--modversion', 'libxdp'),
    'libbpf': ver('pkg-config', '--modversion', 'libbpf'),
    'tools': {'gcc': ver('gcc', '--version'), 'meson': ver('meson', '--version'),
              'ninja': ver('ninja', '--version')},
    'dependency_installation': False,
}
pathlib.Path(out).write_text(json.dumps(payload, indent=2, sort_keys=True) + '\n')
print(json.dumps(payload['binaries'], indent=2))
PY
echo "DPDK $DPDK2411_VERSION ready: $testpmd"
