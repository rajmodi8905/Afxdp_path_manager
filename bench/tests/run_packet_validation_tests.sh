#!/usr/bin/env bash
set -euo pipefail

repo_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
tmp_dir=$(mktemp -d /tmp/afxdp-bench-packet-test.XXXXXX)
trap 'rm -rf "$tmp_dir"' EXIT INT TERM

cc -std=c11 -Wall -Wextra -Werror -pedantic \
    "$repo_dir/bench/tests/test_bench_packet.c" -o "$tmp_dir/test_bench_packet"
"$tmp_dir/test_bench_packet"
python3 -m unittest -v "$repo_dir/bench/tests/test_path_validator.py" \
    "$repo_dir/bench/tests/test_xdp_probe.py"
echo "benchmark packet validation tests: PASS"
