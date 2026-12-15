#!/usr/bin/env bash
# buildcheck.sh - local, reproducible build check for an XPM worktree.
#
# Usage:
#   buildcheck.sh [-v] <worktree> [-- VAR=VALUE ...]
#       Copy the worktree into a fresh container (read-only mount; nothing is
#       written to the worktree), run `make build` and `make test` there with
#       the cached DPDK 20.05 SDK, print PASS or FAIL with the failing step
#       and the compiler errors. VAR=VALUE pairs after -- are passed to both
#       `make build` and `make test`.
#   buildcheck.sh [-v] --baseline-dpdk [--full] <worktree> [-- EXTRA_CFLAGS=...]
#       Compile the stock-ONVM-over-AF_XDP baseline's DPDK 20.05 net_af_xdp
#       PMD (same revision, target, .config and flags as
#       bench/baselines/onvm_af_xdp/setup.sh) after applying every
#       <worktree>/bench/baselines/onvm_af_xdp/*.patch in C-locale name order
#       with strict `git apply` (-p1 paths relative to the DPDK source root),
#       then relink testpmd against it (~1 min). Patches that touch files
#       outside drivers/net/af_xdp/, or --full, run setup.sh's whole
#       incremental SDK make instead (~5 min). Fails if setup.sh's DPDK
#       revision, target, .config edit or make flags drift from the image.
#       EXTRA_CFLAGS=... after -- is appended to setup.sh's flags as
#       EXTRA_CFLAGS="-Wno-error <yours>" (e.g. -- EXTRA_CFLAGS=-DAF_XDP_TX_DIAG)
#       and checked in the PMD's recorded compile command. With --full a
#       changed EXTRA_CFLAGS recompiles the whole SDK (~10 min).
#   buildcheck.sh --build-image     (re)build the image, then exit
#   -v  stream the full build output instead of only the summary.
#
# Extra compiler flags: use EXTRA_CFLAGS, e.g.
#   buildcheck.sh <wt> -- EXTRA_CFLAGS=-DAFXDP_PROFILE_DEMAND
# DPDK legacy make (mk/internal/rte.compile-pre.mk, C_TO_O)
# appends EXTRA_CFLAGS to every C compile command, and make forwards
# command-line variables through MAKEFLAGS into the plain `make` calls that
# scripts/build.sh and scripts/test.sh run. It reaches the manager, onvm/lib,
# onvm_nflib, both NFs and the two DPDK unit-test programs; the BPF object
# (clang, BPF_FLAGS) and the gcc-only helper tests do not use it. The summary
# prints, per component, how many compile commands received each flag.
# Note: a command-line EXTRA_CFLAGS replaces the manager Makefile's own
# `EXTRA_CFLAGS += -fno-strict-aliasing`; add that flag too to keep it.
# Do NOT use CFLAGS=... : it replaces every Makefile's CFLAGS (-DUSE_COMBINED,
# include paths, -Werror) and the build fails. USER_FLAGS only reaches
# onvm/lib, onvm_nflib and the NFs, not the manager.
#
# Exit status: 0 PASS, 1 FAIL, 2 usage or environment error.
# Logs: <this directory>/logs/<run-id>/ (build.log, test.log, ...).
# Image: $XPM_BUILDCHECK_IMAGE (default xpm-buildcheck:latest), built from the
# Dockerfile next to this script on first use (~1 h under Rosetta).
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
image=${XPM_BUILDCHECK_IMAGE:-xpm-buildcheck:latest}
docker=${DOCKER:-$(command -v docker || echo /usr/local/bin/docker)}

usage() { sed -n '2,/^set -euo/p' "${BASH_SOURCE[0]}" | sed '$d; s/^# \{0,1\}//'; exit 2; }
die() { echo "buildcheck: $*" >&2; exit 2; }

mode=main verbose=0 build_only=0 full=0 worktree=
while (($#)); do
    case $1 in
        --baseline-dpdk) mode=baseline-dpdk ;;
        -v|--verbose) verbose=1 ;;
        --full) full=1 ;;
        --build-image) build_only=1 ;;
        -h|--help) usage ;;
        --) shift; break ;;
        -*) die "unknown option $1 (see --help)" ;;
        *) [[ -z $worktree ]] || die "only one worktree may be given"; worktree=$1 ;;
    esac
    shift
done
make_vars=("$@")   # bash 3.2 (macOS): expand as ${make_vars[@]+"${make_vars[@]}"}

"$docker" info >/dev/null 2>&1 \
    || die "Docker daemon not reachable; start Docker Desktop (open -a Docker) and retry."

build_image() {
    echo "buildcheck: building image $image from $here/Dockerfile (cached layers are reused)"
    "$docker" build --platform linux/amd64 -t "$image" "$here"
}
if ((build_only)); then build_image; exit; fi

[[ -n $worktree ]] || usage
[[ -d $worktree ]] || die "worktree not found: $worktree"
worktree=$(cd "$worktree" && pwd -P)
if [[ $mode == baseline-dpdk ]]; then
    for var in ${make_vars[@]+"${make_vars[@]}"}; do
        [[ $var == EXTRA_CFLAGS=* ]] || die "--baseline-dpdk accepts only EXTRA_CFLAGS=... after --, got: $var"
    done
    [[ -f $worktree/bench/baselines/onvm_af_xdp/setup.sh ]] \
        || die "$worktree has no bench/baselines/onvm_af_xdp/setup.sh"
else
    ((full == 0)) || die "--full only applies to --baseline-dpdk"
    [[ -f $worktree/Makefile && -f $worktree/scripts/build.sh ]] \
        || die "$worktree does not look like an XPM worktree (Makefile, scripts/build.sh)"
    for var in ${make_vars[@]+"${make_vars[@]}"}; do
        [[ $var =~ ^[A-Za-z_][A-Za-z0-9_]*=.*$ ]] || die "after -- only VAR=VALUE is accepted, got: $var"
    done
fi

"$docker" image inspect "$image" >/dev/null 2>&1 || build_image

# Provenance, and the guard that the image's cached SDK is the one the
# worktree pins (the container never sees the worktree's .git).
if git -C "$worktree" rev-parse --git-dir >/dev/null 2>&1; then
    head=$(git -C "$worktree" rev-parse --short=12 HEAD)
    dirty=$(git -C "$worktree" status --porcelain --ignore-submodules=all | wc -l | tr -d ' ')
    echo "buildcheck: worktree $worktree @ $head ($dirty uncommitted path(s))"
    if [[ $mode == main ]]; then
        pinned=$(git -C "$worktree" ls-files -s dpdk | awk '$1 == "160000" {print $2}')
        image_sdk=$("$docker" image inspect "$image" --format '{{range .Config.Env}}{{println .}}{{end}}' \
            | sed -n 's/^XPM_SDK_COMMIT=//p')
        if [[ -n $pinned && $pinned != "$image_sdk" ]]; then
            echo "RESULT: FAIL  (worktree pins dpdk $pinned but image $image caches $image_sdk;"
            echo "        rebuild: docker build --platform linux/amd64 --build-arg DPDK_PINNED_COMMIT=$pinned -t $image $here)"
            exit 1
        fi
    fi
else
    echo "buildcheck: $worktree is not a git checkout; skipping the DPDK pin check"
fi

run_id=$(date +%Y%m%d-%H%M%S)-$$-$mode
logdir=$here/logs/$run_id
mkdir -p "$logdir"
echo "buildcheck: mode=$mode image=$image logs=$logdir"
start=$(date +%s)
set +e
"$docker" run --rm --platform linux/amd64 --network none \
    --mount "type=bind,source=$worktree,target=/src,readonly" \
    --mount "type=bind,source=$logdir,target=/out" \
    -e XPM_HOST_LOGDIR="$logdir" -e XPM_VERBOSE="$verbose" -e XPM_BASELINE_FULL="$full" \
    "$image" "$mode" -- ${make_vars[@]+"${make_vars[@]}"} 2>&1 | tee "$logdir/summary.txt"
status=${PIPESTATUS[0]}
set -e
echo "buildcheck: wall time $(( $(date +%s) - start )) s (exit $status)"
exit "$status"
