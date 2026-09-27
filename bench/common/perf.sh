#!/usr/bin/env bash
set -euo pipefail

common_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=lib.sh
source "$common_dir/lib.sh"
repo_dir=$(bench_repo_dir)
bench_load_config "$repo_dir"

output=
duration=10
cpu_set=${DUT_BENCH_CPUS}
command=()

while (($#)); do
    case $1 in
        --output) output=${2:?missing output}; shift 2 ;;
        --duration) duration=${2:?missing duration}; shift 2 ;;
        --cpu-set) cpu_set=${2:?missing CPU set}; shift 2 ;;
        --) shift; command=("$@"); break ;;
        -h|--help)
            echo "usage: $0 --output FILE [--duration SEC] [--cpu-set LIST] [-- COMMAND ...]"
            exit 0
            ;;
        *) echo "unknown option: $1" >&2; exit 64 ;;
    esac
done

[[ -n $output ]] || { echo "--output is required" >&2; exit 64; }
[[ $duration =~ ^[0-9]+([.][0-9]+)?$ ]] || {
    echo "--duration must be numeric" >&2; exit 64;
}
[[ $cpu_set =~ ^[0-9,-]+$ ]] || { echo "invalid CPU set: $cpu_set" >&2; exit 64; }
bench_require_root
command -v perf >/dev/null || { echo "perf is unavailable; installation is not attempted" >&2; exit 69; }
mkdir -p "$(dirname "$output")"

events=cycles,instructions,cache-references,cache-misses,context-switches,cpu-migrations,task-clock
if (("${#command[@]}" == 0)); then
    command=(sleep "$duration")
fi

echo "perf CPU set: $cpu_set"
LC_ALL=C exec perf stat -a -C "$cpu_set" -x ';' -e "$events" \
    -o "$output" -- "${command[@]}"
