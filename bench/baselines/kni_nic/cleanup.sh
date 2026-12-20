#!/usr/bin/env bash
set -u

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../../.." && pwd)
common_dir="$repo_dir/bench/common"
# shellcheck source=../../common/lib.sh
source "$common_dir/lib.sh"
bench_load_config "$repo_dir"

state_dir=${1:-}
bench_require_root || exit $?
bench_validate_state_dir "$state_dir" || exit $?
status=0

if [[ -f $state_dir/kni-clsact.owned && -e /sys/class/net/amma_kni0 ]]; then
    if tc qdisc show dev amma_kni0 | grep -q 'clsact'; then
        tc qdisc del dev amma_kni0 clsact || status=1
    fi
fi

"$common_dir/cleanup.sh" "$state_dir" || status=1
if [[ -s $state_dir/gen-afxdp-mtu.before ]]; then
    original_mtu=$(<"$state_dir/gen-afxdp-mtu.before")
    current_mtu=$(<"/sys/class/net/$GEN_AF_XDP/mtu")
    if [[ $original_mtu =~ ^[0-9]+$ && $current_mtu != "$original_mtu" ]]; then
        ip link set dev "$GEN_AF_XDP" mtu "$original_mtu" || status=1
    fi
fi

if [[ -f $state_dir/rte_kni.owned ]]; then
    if [[ -d /sys/module/rte_kni ]]; then
        rmmod rte_kni || status=1
    fi
    [[ ! -d /sys/module/rte_kni ]] || status=1
fi
[[ ! -e /sys/class/net/amma_kni0 ]] || status=1
exit "$status"
