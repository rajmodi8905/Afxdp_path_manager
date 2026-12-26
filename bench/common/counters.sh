#!/usr/bin/env bash
set -euo pipefail

common_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=lib.sh
source "$common_dir/lib.sh"
repo_dir=$(bench_repo_dir)
bench_load_config "$repo_dir"

output=
interfaces=()
while (($#)); do
    case $1 in
        --output) output=${2:?missing output}; shift 2 ;;
        --interfaces)
            shift
            while (($#)) && [[ $1 != --* ]]; do interfaces+=("$1"); shift; done
            ;;
        -h|--help)
            echo "usage: $0 --output FILE [--interfaces IFACE ...]"
            exit 0
            ;;
        *) echo "unknown option: $1" >&2; exit 64 ;;
    esac
done
[[ -n $output ]] || { echo "--output is required" >&2; exit 64; }
if (("${#interfaces[@]}" == 0)); then
    interfaces=("$DUT_AF_XDP" "$DUT_DPDK" "$GEN_AF_XDP" "$GEN_DPDK")
fi
exec python3 "$common_dir/counters.py" --output "$output" "${interfaces[@]}"
