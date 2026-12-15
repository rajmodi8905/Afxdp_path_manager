#!/usr/bin/env python3
"""Normalize one benchmark repetition into the canonical CSV schema."""

from __future__ import annotations

import argparse
import csv
import json
import math
import pathlib
from typing import Any

FIELDS = [
    "schema_version",
    "benchmark",
    "variant",
    "frame_size",
    "run",
    "generator",
    "dut_cpu_set",
    "duration_seconds",
    "offered_packets",
    "received_packets",
    "offered_pps",
    "offered_gbps",
    "rx_pps",
    "rx_gbps",
    "loss_pct",
    "latency_samples",
    "latency_p50_us",
    "latency_p95_us",
    "latency_p99_us",
    "latency_p999_us",
    "cpu_cycles",
    "instructions",
    "cache_references",
    "cache_misses",
    "context_switches",
    "cpu_migrations",
    "task_clock_ms",
    "cycles_per_packet",
    "cache_misses_per_packet",
    "context_switches_per_second",
    "context_switches_per_million_packets",
    "correctness_pass",
    "valid_packets",
    "wrong_magic",
    "wrong_path_id",
    "wrong_hop_count",
    "duplicates",
    "out_of_order_packets",
    "missing_sequence_numbers",
    "malformed_packets",
]

PERF_EVENTS = {
    "cycles": "cpu_cycles",
    "instructions": "instructions",
    "cache-references": "cache_references",
    "cache-misses": "cache_misses",
    "context-switches": "context_switches",
    "cpu-migrations": "cpu_migrations",
    "task-clock": "task_clock_ms",
}


def load_json(path: pathlib.Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as stream:
        value = json.load(stream)
    if not isinstance(value, dict):
        raise ValueError(f"{path}: expected a JSON object")
    return value


def numeric(value: str) -> float:
    cleaned = value.strip().replace(",", "")
    if cleaned.startswith("<"):
        raise ValueError(f"perf counter unavailable: {cleaned}")
    result = float(cleaned)
    if not math.isfinite(result):
        raise ValueError(f"non-finite perf counter: {cleaned}")
    return result


def parse_perf(path: pathlib.Path) -> dict[str, float]:
    counters: dict[str, float] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        if not raw or raw.startswith("#"):
            continue
        fields = [field.strip() for field in raw.split(";")]
        if len(fields) < 3:
            continue
        event = fields[2].split(":", 1)[0]
        target = PERF_EVENTS.get(event)
        if target is None:
            continue
        value = numeric(fields[0])
        if event == "task-clock":
            unit = fields[1].lower()
            if unit in {"seconds", "sec", "s"}:
                value *= 1000.0
            elif unit in {"usec", "us"}:
                value /= 1000.0
        counters[target] = value

    missing = sorted(set(PERF_EVENTS.values()) - set(counters))
    if missing:
        raise ValueError(f"{path}: missing perf counters: {', '.join(missing)}")
    return counters


def counter_value(snapshot: dict[str, Any], interface: str, counter: str) -> int:
    try:
        value = snapshot["interfaces"][interface]["sysfs"][counter]
    except (KeyError, TypeError) as error:
        raise ValueError(
            f"counter {counter!r} missing for interface {interface!r}"
        ) from error
    if not isinstance(value, int):
        raise ValueError(f"counter {counter!r} for {interface!r} is not an integer")
    return value


def ratio(numerator: float, denominator: float) -> float | None:
    return numerator / denominator if denominator else None


def finite_nonnegative(value: float, label: str) -> float:
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{label} must be finite and non-negative")
    return value


def display(value: object) -> object:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if value.is_integer():
            return int(value)
        return format(value, ".12g")
    return value


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--metadata", type=pathlib.Path, required=True)
    parser.add_argument("--perf", type=pathlib.Path, required=True)
    parser.add_argument("--counters-before", type=pathlib.Path, required=True)
    parser.add_argument("--counters-after", type=pathlib.Path, required=True)
    parser.add_argument("--rx-interface", required=True)
    parser.add_argument("--duration", type=float, required=True)
    offered = parser.add_mutually_exclusive_group(required=True)
    offered.add_argument("--offered-packets", type=float)
    offered.add_argument("--offered-pps", type=float)
    parser.add_argument("--received-packets", type=float)
    parser.add_argument("--latency", type=pathlib.Path)
    parser.add_argument("--validation", type=pathlib.Path)
    parser.add_argument("--output", type=pathlib.Path, required=True)
    args = parser.parse_args()

    duration = finite_nonnegative(args.duration, "duration")
    if duration == 0:
        raise ValueError("duration must be greater than zero")
    metadata = load_json(args.metadata)
    before = load_json(args.counters_before)
    after = load_json(args.counters_after)
    perf = parse_perf(args.perf)

    if args.offered_packets is not None:
        offered_packets = finite_nonnegative(args.offered_packets, "offered packets")
        offered_pps = offered_packets / duration
    else:
        offered_pps = finite_nonnegative(args.offered_pps, "offered pps")
        offered_packets = offered_pps * duration

    if args.received_packets is None:
        received_packets = (
            counter_value(after, args.rx_interface, "rx_packets")
            - counter_value(before, args.rx_interface, "rx_packets")
        )
        if received_packets < 0:
            raise ValueError("RX packet counter decreased during the measurement")
    else:
        received_packets = finite_nonnegative(
            args.received_packets, "received packets"
        )

    frame_size = metadata.get("frame_size")
    if not isinstance(frame_size, int) or not 64 <= frame_size <= 1518:
        raise ValueError("metadata frame_size must be an integer from 64 to 1518")
    rx_pps = received_packets / duration
    wire_bytes = frame_size + 20
    offered_gbps = offered_pps * wire_bytes * 8 / 1_000_000_000
    rx_gbps = rx_pps * wire_bytes * 8 / 1_000_000_000
    loss_pct = (
        max(0.0, offered_packets - received_packets) * 100 / offered_packets
        if offered_packets
        else 0.0
    )

    latency = load_json(args.latency) if args.latency else {}
    validation = load_json(args.validation) if args.validation else {}
    core_allocation = metadata.get("core_allocation") or {}
    row: dict[str, object] = {
        "schema_version": 1,
        "benchmark": metadata.get("benchmark"),
        "variant": metadata.get("variant"),
        "frame_size": frame_size,
        "run": metadata.get("run"),
        "generator": metadata.get("generator_type"),
        "dut_cpu_set": core_allocation.get("dut"),
        "duration_seconds": duration,
        "offered_packets": offered_packets,
        "received_packets": received_packets,
        "offered_pps": offered_pps,
        "offered_gbps": offered_gbps,
        "rx_pps": rx_pps,
        "rx_gbps": rx_gbps,
        "loss_pct": loss_pct,
        **perf,
        "cycles_per_packet": ratio(perf["cpu_cycles"], received_packets),
        "cache_misses_per_packet": ratio(
            perf["cache_misses"], received_packets
        ),
        "context_switches_per_second": perf["context_switches"] / duration,
        "context_switches_per_million_packets": (
            ratio(perf["context_switches"] * 1_000_000, received_packets)
        ),
    }
    for field in (
        "latency_samples",
        "latency_p50_us",
        "latency_p95_us",
        "latency_p99_us",
        "latency_p999_us",
    ):
        row[field] = latency.get(field)
    row["correctness_pass"] = validation.get("passed")
    for field in (
        "valid_packets",
        "wrong_magic",
        "wrong_path_id",
        "wrong_hop_count",
        "duplicates",
        "out_of_order_packets",
        "missing_sequence_numbers",
        "malformed_packets",
    ):
        row[field] = validation.get(field)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS, extrasaction="raise")
        writer.writeheader()
        writer.writerow({field: display(row.get(field)) for field in FIELDS})
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
