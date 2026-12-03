#!/usr/bin/env bash
set -euo pipefail

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "$script_dir/../../.." && pwd)
common_dir="$repo_dir/bench/common"
# shellcheck source=../../common/lib.sh
source "$common_dir/lib.sh"
bench_load_config "$repo_dir"

output=${1:?usage: parse.sh OUTPUT BENCHMARK VARIANT EXPECTED_PACKETS DURATION STAGES}
benchmark=${2:?missing benchmark}
variant=${3:?missing variant}
expected=${4:?missing expected packets}
duration=${5:?missing duration}
stages=${6:?missing stages}

python3 - "$output/raw/app.log" "$output/probe/validation.json" \
    "$output/raw/kernel-contract.json" "$output/raw/fairness.json" \
    "$output/flash-summary.json" "$expected" "$BENCH_LOSS_THRESHOLD_PCT" \
    "$variant" "$stages" <<'PY'
import json
import pathlib
import sys

(log_path, validation_path, kernel_path, fairness_path, output_path,
 expected_raw, threshold_raw, variant, stages_raw) = sys.argv[1:]
expected = int(expected_raw)
threshold = float(threshold_raw)
stages = int(stages_raw)

def load(path):
    return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))

stats = None
for line in reversed(pathlib.Path(log_path).read_text(
        encoding="utf-8", errors="replace").splitlines()):
    try:
        candidate = json.loads(line)
    except json.JSONDecodeError:
        continue
    if candidate.get("flash_benchmark") is True:
        stats = candidate
        break
if stats is None:
    raise SystemExit("FLASH application did not emit final benchmark counters")

validation = load(validation_path)
kernel = load(kernel_path)
fairness = load(fairness_path)
valid = int(validation["valid_packets"])
loss_pct = (expected - valid) * 100.0 / expected
minimum_stage_packets = expected * stages

failures = []
if not validation.get("passed"):
    failures.append("sequence/path/hop validation")
if loss_pct > threshold:
    failures.append(f"loss {loss_pct:.6f}% exceeds {threshold}%")
if int(stats["rx_packets"]) < minimum_stage_packets:
    failures.append("FLASH RX stage counters below expected")
if int(stats["tx_packets"]) < minimum_stage_packets:
    failures.append("FLASH TX stage counters below expected")
for key in ("drops", "kernel_rx_dropped", "kernel_rx_ring_full"):
    if int(stats[key]) != 0:
        failures.append(f"{key} is nonzero")
for key in ("stock_kernel", "flash_kernel_interface_absent",
            "flash_patched_kernel_dependency_absent", "kernel_routes_disabled"):
    if not kernel.get(key):
        failures.append(f"kernel contract failed: {key}")
if fairness.get("packet_batch") != 256 or fairness.get("frame_count") != 65536:
    failures.append("fairness constants do not match the manager")

summary = {
    "schema_version": 1,
    "variant": variant,
    "classification": ("FLASH-vanilla" if variant == "flash_vanilla"
                           else "AF_XDP-US"),
    "stock_kernel": kernel["stock_kernel"],
    "flash_kernel_interface_absent": kernel["flash_kernel_interface_absent"],
    "flash_patched_kernel_dependency_absent": kernel[
        "flash_patched_kernel_dependency_absent"],
    "kernel_routes_disabled": kernel["kernel_routes_disabled"],
    "expected_packets": expected,
    "logical_stages": stages,
    "valid_packets": valid,
    "loss_pct": loss_pct,
    "loss_threshold_pct": threshold,
    "flash_counters": stats,
    "validation": validation,
    "passed": not failures,
    "failures": failures,
}
pathlib.Path(output_path).write_text(
    json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
if failures:
    raise SystemExit("; ".join(failures))
print(valid)
PY

received=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["valid_packets"])' \
    "$output/probe/validation.json")
python3 "$common_dir/result_writer.py" --metadata "$output/metadata.json" \
    --perf "$output/raw/perf.csv" \
    --counters-before "$output/raw/nic-before.json" \
    --counters-after "$output/raw/nic-after.json" \
    --rx-interface "$DUT_AF_XDP" --duration "$duration" \
    --offered-packets "$expected" --received-packets "$received" \
    --latency "$output/raw/latency.json" \
    --validation "$output/probe/validation.json" \
    --output "$output/$benchmark.csv"
