#!/usr/bin/env bash
# Build the root-owned PR #1 review bundle. Runs as raj.modi on amma, NEVER as root.
#   1. Fresh clone of the PR head from GitHub and the README build (clean-build check).
#   2. Two manager builds (release, VALIDATION=1) whose compiled-in NF path is
#      /opt/pr1-e2e/impl-*, made inside a private user+mount namespace so nothing
#      outside this user's files is touched.
#   3. Copies of the exact harness/baselines/generator Harsh measured with.
#   4. MANIFEST.sha256 + bundle.tar, and setup.sh with the bundle hash filled in.
set -Eeuo pipefail
PR_SHA=3de0d27f0de93d08f9e8e60c022527689878a372
HARNESS_SHA=b9fc0be9f910d5f35e6f6673ebf5d754219c9e8e
REPO=https://github.com/rajmodi8905/Afxdp_path_manager.git
ROOT=$HOME/Afxdp_path_manager
INPUTS=$ROOT/bench/results/review-full-20261203/01-loss-load/inputs
W=$HOME/pr1-e2e
JOBS=${JOBS:-16}
[[ $(id -u) -ne 0 ]] || { echo "do not run as root" >&2; exit 1; }
umask 022
mkdir -p "$W"; cd "$W"
exec > >(tee -a "$W/build.log") 2>&1
echo "== $(date -u +%FT%TZ) build-bundle start"

PHASE=${PHASE:-all}   # build = steps 1-2 only; stage = steps 3-4 only
if [[ $PHASE != stage ]]; then
# ---- 1. README clean build -------------------------------------------------
if [[ ! -d src/.git ]]; then
    git clone --recursive --branch final-manager-release "$REPO" src
fi
[[ $(git -C src rev-parse HEAD) == "$PR_SHA" ]] || { echo "PR head moved: $(git -C src rev-parse HEAD)" >&2; exit 1; }
cd src
git submodule update --init dpdk
if [[ ! -f dpdk/x86_64-native-linuxapp-gcc/lib/librte_eal.a ]]; then
    make -C dpdk config T=x86_64-native-linuxapp-gcc O=x86_64-native-linuxapp-gcc
    make -C dpdk O=x86_64-native-linuxapp-gcc -j"$JOBS" RTE_DEVEL_BUILD=n \
        CONFIG_RTE_KNI_KMOD=n CONFIG_RTE_EAL_IGB_UIO=n \
        CONFIG_RTE_LIBRTE_MLX5_PMD=n CONFIG_RTE_LIBRTE_PMD_AF_XDP=n
fi
JOBS=$JOBS make build
make test 2>&1 | tee "$W/readme-make-test.log"
git status --porcelain > "$W/readme-git-status.txt"
cd "$W"
echo "== README build and test passed"

# ---- 2. bundle builds with the /opt NF path compiled in --------------------
rm -rf impl-build && mkdir impl-build
for kind in release validation; do
    cp -a src "impl-build/impl-$kind"
done
unshare -rm bash -Eeuo pipefail -c '
    W=$1; JOBS=$2
    mount -t tmpfs tmpfs /opt
    for kind in release validation; do
        mkdir -p /opt/pr1-e2e/impl-$kind
        mount --bind "$W/impl-build/impl-$kind" /opt/pr1-e2e/impl-$kind
    done
    cd /opt/pr1-e2e/impl-release && make clean && JOBS=$JOBS make build
    cd /opt/pr1-e2e/impl-validation && make clean && VALIDATION=1 JOBS=$JOBS make build
' _ "$W" "$JOBS"
for kind in release validation; do
    strings "impl-build/impl-$kind/onvm/onvm_mgr/build/onvm_mgr_combined" \
        | grep -Fx "/opt/pr1-e2e/impl-$kind/onvm/onvm_mgr/../../examples/bridge/build/bridge" >/dev/null \
        || { echo "impl-$kind: NF path not compiled as /opt/pr1-e2e/impl-$kind" >&2; exit 1; }
done
echo "== namespace builds done"
fi
[[ $PHASE == build ]] && exit 0

# ---- 3. stage the bundle ----------------------------------------------------
S=$W/stage
rm -rf "$S" && mkdir -p "$S"/{sbin,etc}
for kind in release validation; do
    from=impl-build/impl-$kind; to=$S/impl-$kind
    for path in onvm/onvm_mgr/build/onvm_mgr_combined onvm/onvm_mgr/afxdp/af_xdp_kern.o \
                examples/simple_forward/build/simple_forward examples/bridge/build/bridge; do
        install -D -m 0755 "$from/$path" "$to/$path"
    done
    chmod 0644 "$to/onvm/onvm_mgr/afxdp/af_xdp_kern.o"
    # Route gates: script and host profile from cross-chain-communication@b9fc0be,
    # run against the PR build. Same relative layout as that branch.
    mkdir -p "$to/scripts" "$to/config"
    git -C "$ROOT" show "$HARNESS_SHA:scripts/run_combined_traffic_gate.sh" > "$to/scripts/run_combined_traffic_gate.sh"
    git -C "$ROOT" show "$HARNESS_SHA:config/paper-combined.env" > "$to/config/paper-combined.env"
    chmod 0755 "$to/scripts/run_combined_traffic_gate.sh"
    printf 'pr_sha=%s\nbuild=%s\nharness_gate_sha=%s\n' "$PR_SHA" "$kind" "$HARNESS_SHA" > "$to/SOURCE.txt"
    # The harness records `git -C <implementation> rev-parse HEAD`; give it a one-commit
    # history of the PR commit (no hooks, no working-tree files beyond the runtime set).
    git clone -q --bare --depth 1 --branch final-manager-release "file://$W/src" "$to/.git"
    git -C "$to/.git" config core.bare false
    rm -rf "$to/.git/hooks" "$to/.git/FETCH_HEAD"
    [[ $(git -C "$to" rev-parse HEAD) == "$PR_SHA" ]] || { echo "impl-$kind .git HEAD is not $PR_SHA" >&2; exit 1; }
done

# Harness: Harsh's working tree (b9fc0be + teardown fix), without results or caches.
mkdir -p "$S/harness/bench"
rsync -a --exclude results --exclude .build --exclude __pycache__ --exclude '*.pyc' \
    "$ROOT/bench/" "$S/harness/bench/"
mkdir -p "$S/harness/bench/.build"
rsync -a "$ROOT/bench/.build/flash_vanilla" "$ROOT/bench/.build/open_netvm" "$S/harness/bench/.build/"
target=$(readlink "$S/harness/bench/.build/flash_vanilla/current")
rm "$S/harness/bench/.build/flash_vanilla/current"
ln -s "${target#"$ROOT/bench/.build/flash_vanilla/"}" "$S/harness/bench/.build/flash_vanilla/current"
install -D -m 0755 "$INPUTS/bench_capacitygen" "$S/harness/bench/generator/capacitygen/build/bench_capacitygen"
# The runners check these paths inside the harness checkout; point them at the bundle's own PR build.
for path in examples/simple_forward/build/simple_forward examples/bridge/build/bridge \
            onvm/onvm_mgr/build/onvm_mgr_combined onvm/onvm_mgr/afxdp/af_xdp_kern.o; do
    mkdir -p "$S/harness/$(dirname "$path")"
    ln -s "../../../../impl-release/$path" "$S/harness/$path"
    [[ -e $S/harness/$path ]] || { echo "bad harness link $path" >&2; exit 1; }
done
CLEANUP=$ROOT/bench/.build/pr1-full-evaluation/bench/review/runtime_cleanup.py
[[ $(sha256sum < "$CLEANUP" | cut -d' ' -f1) == edd8fd30d15b377e2ec93758611f983228e73ce980f5cf1864eb3713f7f0a0fe ]] \
    || { echo "runtime_cleanup.py is not Harsh's frozen version" >&2; exit 1; }
install -D -m 0644 "$CLEANUP" "$S/harness/bench/review/runtime_cleanup.py"
for env in standalone paired xdp; do install -m 0644 "$INPUTS/$env.env" "$S/etc/$env.env"; done
{
    echo "harness_head=$(git -C "$ROOT" rev-parse HEAD)"
    echo "harness_bench_diff_sha256=$(git -C "$ROOT" diff -- bench | sha256sum | cut -d' ' -f1)"
    git -C "$ROOT" diff --stat -- bench
    echo "generator_sha256=$(sha256sum < "$INPUTS/bench_capacitygen" | cut -d' ' -f1)"
} > "$S/harness/SOURCE.txt"

# Our own libxdp 1.6.3 (README recipe): the installed /usr/local/lib/libxdp.so.1.6.0 is
# owned and writable by an unprivileged user, so root jobs must not load it.
if [[ ! -d xdp-tools ]]; then
    git clone --branch v1.6.3 --depth 1 https://github.com/xdp-project/xdp-tools.git xdp-tools
fi
# /usr/include/bpf on amma no longer matches the libbpf-dev 0.5.0 package (dpkg -V), which breaks
# this build; compile against the packaged headers unpacked as this user.
if [[ ! -d pristine/root/usr/include/bpf ]]; then
    mkdir -p pristine && ( cd pristine && apt-get download libbpf-dev=1:0.5.0-1ubuntu22.04.1 && dpkg-deb -x libbpf-dev_*.deb root )
fi
PRISTINE=$W/pristine/root/usr/include
( cd xdp-tools && git clean -qfdx && CFLAGS="-I$PRISTINE" ./configure >/dev/null )
make -C xdp-tools -j"$JOBS" libxdp PREFIX=/usr/local CPPFLAGS="-I$PRISTINE"
lib=$(find xdp-tools/lib/libxdp -name 'libxdp.so.1.6.0' -type f | head -1)
[[ -n $lib ]] || { echo "libxdp.so.1.6.0 not built" >&2; exit 1; }
install -D -m 0755 "$lib" "$S/lib/libxdp.so.1"
echo "bundled_libxdp_sha256=$(sha256sum < "$lib" | cut -d' ' -f1)" > "$S/lib/SOURCE.txt"
echo "installed_usr_local_libxdp_sha256=$(sha256sum < /usr/local/lib/libxdp.so.1.6.0 | cut -d' ' -f1)" >> "$S/lib/SOURCE.txt"
echo "xdp_tools_head=$(git -C xdp-tools rev-parse HEAD)" >> "$S/lib/SOURCE.txt"
echo "libbpf_headers=libbpf-dev 1:0.5.0-1ubuntu22.04.1 deb sha256 $(sha256sum pristine/libbpf-dev_*.deb | cut -d' ' -f1)" >> "$S/lib/SOURCE.txt"

install -m 0755 "$W/pr1-e2e" "$S/sbin/pr1-e2e"
install -m 0755 "$W/pr1-e2e-revoke" "$S/sbin/pr1-e2e-revoke"
install -m 0644 "$W/sudoers.template" "$S/etc/sudoers.template"

# Ownership/permission normalisation (setup re-does this as root).
find "$S" -type d -exec chmod 0755 {} +
find "$S" -type f -exec chmod go-w {} +

# ---- 4. manifest, tar, setup hash ------------------------------------------
[[ -z $(find "$S" \( -links +1 -type f \) -print -quit) ]] || { echo "hard links in stage" >&2; exit 1; }
[[ -z $(find "$S" -type l -lname '/*' -print -quit) ]] || { echo "absolute symlinks in stage" >&2; exit 1; }
( cd "$S" && find . -type f ! -name 'MANIFEST.*' -print0 | sort -z | xargs -0 sha256sum > MANIFEST.sha256
  find . -type l -printf '%p -> %l\n' | sort > MANIFEST.links )
tar --sort=name --owner=0 --group=0 --numeric-owner -C "$S" -cf "$W/bundle.tar" .
BUNDLE_SHA=$(sha256sum "$W/bundle.tar" | cut -d' ' -f1)
sed "s/@BUNDLE_SHA256@/$BUNDLE_SHA/" "$W/setup.template.sh" > "$W/setup.sh"
chmod 0644 "$W/setup.sh"
echo "== bundle.tar sha256 $BUNDLE_SHA"
echo "== setup.sh   sha256 $(sha256sum "$W/setup.sh" | cut -d' ' -f1)"
du -sh "$W/bundle.tar"
echo "== $(date -u +%FT%TZ) build-bundle done"
