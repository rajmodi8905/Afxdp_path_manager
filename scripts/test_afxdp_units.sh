#!/usr/bin/env bash
set -euo pipefail

repo_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
test_bin=$(mktemp /tmp/afxdp-helper-test.XXXXXX)
trap 'rm -f "$test_bin"' EXIT

pkg_cflags=$(pkg-config --cflags libxdp libbpf)
read -r -a pkg_flags <<< "$pkg_cflags"

gcc -std=gnu11 -Wall -Wextra -Werror \
    "${pkg_flags[@]}" \
    -I"$repo_dir/onvm/onvm_mgr/afxdp" \
    "$repo_dir/tests/afxdp_helpers/main.c" -o "$test_bin"
"$test_bin"
echo "AF_XDP helper tests: PASS"

# Ingress profile hooks (-DAFXDP_PROFILE_INGRESS), against fake xsk rings.
gcc -std=gnu11 -Wall -Wextra -Werror -DAFXDP_PROFILE_INGRESS \
    "${pkg_flags[@]}" \
    -I"$repo_dir/onvm/onvm_mgr/afxdp" \
    "$repo_dir/tests/ingress_prof/main.c" -o "$test_bin"
"$test_bin"
# Deployment experiments (P5): XDP pass-rule parser and native flow_monitor table.
for unit in pass_rules flow_monitor; do
    gcc -std=gnu11 -Wall -Wextra -Werror -I"$repo_dir/onvm/onvm_mgr/afxdp" \
        "$repo_dir/tests/p5_units/$unit.c" -o "$test_bin"
    "$test_bin"
done
gcc -std=gnu11 -Wall -Wextra -Werror -I"$repo_dir/bench/generator/capacitygen" \
    "$repo_dir/tests/p5_units/ipv4_udp.c" -o "$test_bin"
"$test_bin"
# Decision logic of af_xdp_kern.c as plain C (mock helpers; not the verifier).
gcc -std=gnu11 -Wall -Wextra -Werror -Wno-unused-function -no-pie \
    -I"$repo_dir/tests/p5_units/mock" "$repo_dir/tests/p5_units/xdp_policy.c" -o "$test_bin"
"$test_bin"
