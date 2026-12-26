#!/usr/bin/env bash
set -u

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../../.." && pwd)
# shellcheck source=../../common/lib.sh
source "$repo_dir/bench/common/lib.sh"

state_dir=${1:-}
bench_require_root || exit $?
bench_validate_state_dir "$state_dir" || exit $?
status=0

if [[ -f $state_dir/rte_kni.owned ]]; then
    if [[ -d /sys/module/rte_kni ]]; then
        rmmod rte_kni || status=1
    fi
    [[ ! -d /sys/module/rte_kni ]] || status=1
fi
[[ ! -e /sys/class/net/amma_kni0 ]] || status=1
exit "$status"
