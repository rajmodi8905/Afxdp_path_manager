#!/usr/bin/env bash
set -euo pipefail

common_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=lib.sh
source "$common_dir/lib.sh"
repo_dir=$(bench_repo_dir)
bench_load_config "$repo_dir"

output=
state_dir=
prepare=0
report_only=0

usage() {
    cat <<EOF
usage: $0 [OUTPUT] [--output FILE] [--state-dir DIR] [--prepare] [--report-only]

Collect metadata and enforce the amma topology/correctness gate without
starting traffic. --prepare temporarily applies queue, hugepage, and optional
CPU-governor settings, then restores them before exit.
EOF
}

while (($#)); do
    case $1 in
        --output) output=${2:?missing --output value}; shift 2 ;;
        --state-dir) state_dir=${2:?missing --state-dir value}; shift 2 ;;
        --prepare) prepare=1; shift ;;
        --report-only) report_only=1; shift ;;
        -h|--help) usage; exit 0 ;;
        -*) echo "unknown option: $1" >&2; usage >&2; exit 64 ;;
        *)
            [[ -z $output ]] || { echo "multiple output paths" >&2; exit 64; }
            output=$1
            shift
            ;;
    esac
done

if [[ -z $output ]]; then
    run_dir="$repo_dir/bench/results/preflight-$(date -u +%Y%m%dT%H%M%SZ)"
    output="$run_dir/metadata.json"
else
    output=$(realpath -m "$output")
    run_dir=$(dirname "$output")
fi
mkdir -p "$run_dir"
if [[ -z $state_dir ]]; then
    case $run_dir in
        "$repo_dir"/bench/results/*) state_dir="$run_dir/raw/preflight" ;;
        *) state_dir=$(mktemp -d /tmp/afxdp-bench-preflight.XXXXXX) ;;
    esac
fi
state_dir=$(realpath -m "$state_dir")
bench_validate_state_dir "$state_dir"
mkdir -p "$state_dir"

cleanup_needed=0
cleanup() {
    local status=$?
    trap - EXIT INT TERM
    if (( cleanup_needed == 1 )); then
        "$common_dir/cleanup.sh" "$state_dir" || status=1
    fi
    exit "$status"
}
trap cleanup EXIT INT TERM

"$common_dir/xdp.sh" snapshot "$state_dir"
"$common_dir/nic.sh" snapshot "$state_dir"
"$common_dir/cpu.sh" snapshot "$state_dir"
"$common_dir/hugepages.sh" snapshot "$state_dir"

if (( prepare == 1 )); then
    bench_require_root
    cleanup_needed=1
    "$common_dir/cpu.sh" prepare "$state_dir"
    "$common_dir/hugepages.sh" prepare "$state_dir"
    "$common_dir/nic.sh" prepare "$state_dir"
    if [[ -n ${BENCH_PREFLIGHT_HOLD_SECONDS:-} ]]; then
        [[ $BENCH_PREFLIGHT_HOLD_SECONDS =~ ^[0-9]+$ ]] || {
            echo "BENCH_PREFLIGHT_HOLD_SECONDS must be an integer" >&2
            exit 64
        }
        echo "preflight prepared; holding for ${BENCH_PREFLIGHT_HOLD_SECONDS}s"
        sleep "$BENCH_PREFLIGHT_HOLD_SECONDS"
    fi
fi

initial="$state_dir/metadata-initial.json"
checks="$state_dir/checks.json"
python3 "$common_dir/metadata.py" --output "$initial"
check_status=0
python3 "$common_dir/preflight_checks.py" "$initial" "$checks" || check_status=$?
python3 "$common_dir/metadata.py" --output "$output" --checks "$checks"

echo "metadata snapshot: $output"
echo "preflight state: $state_dir"
if (( check_status != 0 && report_only == 0 )); then
    echo "preflight failed; see $checks" >&2
    exit "$check_status"
fi

if (( check_status == 0 )); then
    echo "preflight: PASS"
else
    echo "preflight: FAIL (report-only)"
fi
