#!/usr/bin/env bash
set -euo pipefail

samples=${1:-}
output=${2:-}
[[ -n $samples && -n $output ]] || {
    echo "usage: $0 SAMPLES_US_FILE OUTPUT_JSON" >&2
    exit 64
}
[[ -r $samples ]] || { echo "cannot read latency samples: $samples" >&2; exit 66; }
mkdir -p "$(dirname "$output")"

python3 - "$samples" "$output" <<'PY'
import json
import math
import pathlib
import sys

source, destination = map(pathlib.Path, sys.argv[1:])
values = []
for line_number, raw in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
    line = raw.strip()
    if not line or line.startswith("#"):
        continue
    try:
        value = float(line)
    except ValueError as error:
        raise SystemExit(f"{source}:{line_number}: non-numeric sample: {line}") from error
    if not math.isfinite(value) or value < 0:
        raise SystemExit(f"{source}:{line_number}: latency must be finite and non-negative")
    values.append(value)
values.sort()

def percentile(fraction):
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    position = (len(values) - 1) * fraction
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return values[lower]
    return values[lower] + (values[upper] - values[lower]) * (position - lower)

payload = {
    "latency_samples": len(values),
    "latency_p50_us": percentile(0.50),
    "latency_p95_us": percentile(0.95),
    "latency_p99_us": percentile(0.99),
    "latency_p999_us": percentile(0.999),
}
destination.write_text(
    json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
)
print(destination)
PY
