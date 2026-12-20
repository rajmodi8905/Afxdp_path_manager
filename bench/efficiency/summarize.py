#!/usr/bin/env python3
"""Summarize perf and component CPU attribution per forwarded packet."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

EVENTS = {
    "cycles": "cycles", "instructions": "instructions",
    "cache-references": "cache_references", "cache-misses": "cache_misses",
    "context-switches": "context_switches", "cpu-migrations": "cpu_migrations",
    "task-clock": "task_clock_ms",
}


def perf_values(path: Path) -> dict[str, float]:
    result: dict[str, float] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        fields = [field.strip() for field in line.split(";")]
        if len(fields) < 3:
            continue
        event = fields[2].split(":", 1)[0]
        if event not in EVENTS or fields[0].startswith("<"):
            continue
        value = float(fields[0].replace(",", ""))
        if event == "task-clock" and fields[1].lower() in {"seconds", "sec", "s"}:
            value *= 1000
        result[EVENTS[event]] = value
    missing = set(EVENTS.values()) - set(result)
    if missing:
        raise ValueError(f"missing perf counters: {', '.join(sorted(missing))}")
    return result


def analyze(perf: dict[str, float], attribution: dict[str, Any],
            packets: int, duration: float) -> dict[str, Any]:
    if packets <= 0 or duration <= 0:
        raise ValueError("packets and duration must be positive")
    if not attribution.get("passed"):
        raise ValueError("component attribution did not pass")
    components = attribution.get("components", [])
    required = set(attribution.get("required_components", []))
    present = {item.get("component") for item in components
               if (int(item.get("cpu_time_ns", 0)) > 0 or
                   sum(int(value) for value in
                       item.get("softirq", {}).values()) > 0)}
    absent = sorted(required - present)
    if absent:
        raise ValueError(f"components without CPU evidence: {', '.join(absent)}")
    cycles = perf["cycles"]
    cache_misses = perf["cache_misses"]
    cache_references = perf["cache_references"]
    context_switches = perf["context_switches"]
    active_cores = float(attribution.get("active_core_equivalents", 0))
    if not math.isfinite(active_cores) or active_cores < 0:
        raise ValueError("invalid active core count")
    return {
        "schema_version": 1,
        "forwarded_packets": packets,
        "duration_seconds": duration,
        "cycles_per_packet": cycles / packets,
        "cache_misses_per_packet": cache_misses / packets,
        "cache_miss_rate": cache_misses / cache_references if cache_references else None,
        "context_switches_per_second": context_switches / duration,
        "context_switches_per_million_packets": context_switches * 1_000_000 / packets,
        "total_active_dut_cores": active_cores,
        "aggregate_cpu_utilization_pct": active_cores * 100,
        "components": components,
        "kernel_components": [item for item in components if item.get("domain") == "kernel"],
        "perf": perf,
        "passed": True,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--perf", type=Path, required=True)
    parser.add_argument("--attribution", type=Path, required=True)
    parser.add_argument("--packets", type=int, required=True)
    parser.add_argument("--duration", type=float, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    attribution = json.loads(args.attribution.read_text(encoding="utf-8"))
    result = analyze(perf_values(args.perf), attribution, args.packets, args.duration)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n",
                           encoding="utf-8")
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
