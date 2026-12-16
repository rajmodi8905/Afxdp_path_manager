#!/usr/bin/env bash
set -euo pipefail

repo_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
tmp_dir=$(mktemp -d /tmp/afxdp-measurement-test.XXXXXX)
trap 'rm -rf "$tmp_dir"' EXIT INT TERM

bash -n "$repo_dir/bench/common/perf.sh" \
    "$repo_dir/bench/common/counters.sh" "$repo_dir/bench/common/latency.sh"
python3 -m unittest -v "$repo_dir/bench/tests/test_preflight_checks.py"
python3 -m unittest -v "$repo_dir/bench/tests/test_paper_point.py"
python3 -m unittest -v "$repo_dir/bench/tests/test_capacity_campaign.py"
python3 -m unittest -v "$repo_dir/bench/tests/test_capacity_report.py"
python3 -m unittest -v "$repo_dir/bench/tests/test_paper_campaign.py"
python3 -m unittest -v "$repo_dir/bench/tests/test_paper_report.py"
python3 -m unittest -v "$repo_dir/bench/tests/test_result_writer.py"
python3 -m unittest -v "$repo_dir/bench/tests/test_native_only_audit.py"
python3 -m unittest -v "$repo_dir/bench/tests/test_onvm_only_audit.py"
python3 -m unittest -v "$repo_dir/bench/tests/test_flash_baseline.py"
python3 -m unittest -v "$repo_dir/bench/tests/test_open_netvm_baseline.py"
python3 -m unittest -v "$repo_dir/bench/tests/test_crosschain_audit.py"
python3 -m unittest -v "$repo_dir/bench/tests/test_combined_benchmark.py"
python3 -m unittest -v "$repo_dir/bench/tests/test_kni_bridge.py"
python3 -m unittest -v "$repo_dir/bench/tests/test_kni_nic.py"
python3 -m unittest -v "$repo_dir/bench/tests/test_throughput_search.py"
python3 -m unittest -v "$repo_dir/bench/tests/test_latency_under_load.py"
python3 -m unittest -v "$repo_dir/bench/tests/test_efficiency.py"
python3 -m unittest -v "$repo_dir/bench/tests/test_master_runner.py"
python3 -m unittest -v "$repo_dir/bench/tests/test_analysis.py"
python3 -m unittest -v "$repo_dir/bench/tests/test_ingress_rootcause.py"
python3 -m unittest -v "$repo_dir/research/sigmetrics_revision/campaigns/p2-ingress/test_sweep.py"
printf '1\n2\n3\n4\n' >"$tmp_dir/latency-us.txt"
"$repo_dir/bench/common/latency.sh" \
    "$tmp_dir/latency-us.txt" "$tmp_dir/latency.json"
python3 - "$tmp_dir/latency.json" <<'PY'
import json
import pathlib
import sys

result = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
assert result["latency_samples"] == 4
assert result["latency_p50_us"] == 2.5
PY
echo "common measurement tests: PASS"
