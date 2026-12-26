#!/usr/bin/env bash
# Fail-stop tests of the NF library's deferred drop (no NIC, no hugepages).
set -euo pipefail
repo_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
rte_sdk=${RTE_SDK:-$repo_dir/dpdk}
rte_target=${RTE_TARGET:-x86_64-native-linuxapp-gcc}
allowed=$(taskset -pc $$ | awk -F': ' '{print $2}')
first_group=${allowed%%,*}
test_core=${first_group%%-*}
make -C "$repo_dir/tests/nf_drop_recovery" clean RTE_SDK="$rte_sdk" RTE_TARGET="$rte_target" >/dev/null
make -C "$repo_dir/tests/nf_drop_recovery" -j2 RTE_SDK="$rte_sdk" RTE_TARGET="$rte_target"
"$repo_dir/tests/nf_drop_recovery/build/nf_drop_recovery_test" \
    -l "$test_core" -n 1 --no-huge --no-pci --no-shconf --no-telemetry -- "${XPM_DROP_ITERS:-2000}"
