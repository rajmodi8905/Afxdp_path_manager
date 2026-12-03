#!/usr/bin/env python3
"""Fail-closed measurement audit for the full B4 heterogeneous chain."""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
from typing import Any


ANOMALY_FIELDS = (
    "wrong_magic",
    "wrong_path_id",
    "wrong_hop_count",
    "duplicates",
    "out_of_order_packets",
    "missing_sequence_numbers",
    "malformed_packets",
)
PERF_FIELDS = (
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
)
THROUGHPUT_FIELDS = ("offered_pps", "offered_gbps", "rx_pps", "rx_gbps")
PORT_FAILURE_FIELDS = (
    "rx_dropped",
    "tx_dropped",
    "fill_exhausted",
    "allocator_exhausted",
    "holder_exhausted",
    "mbuf_exhausted",
    "invalid_frame_returns",
    "duplicate_frame_returns",
    "wrong_slice_returns",
    "illegal_frame_transitions",
    "copy_rx_failures",
    "copy_tx_failures",
    "kernel_rx_dropped",
    "kernel_rx_invalid_descs",
    "kernel_tx_invalid_descs",
    "kernel_rx_ring_full",
)


def json_records(text: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line.startswith("{"):
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            records.append(value)
    return records


def latest_records(
    records: list[dict[str, Any]],
    identity: str,
    progress_fields: tuple[str, ...],
) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for record in records:
        if identity not in record:
            continue
        key = str(record[identity])
        progress = sum(int(record.get(field, 0)) for field in progress_fields)
        previous = latest.get(key)
        previous_progress = (
            sum(int(previous.get(field, 0)) for field in progress_fields)
            if previous is not None
            else -1
        )
        if progress >= previous_progress:
            latest[key] = record
    return latest


def parse_csv(text: str) -> dict[str, str]:
    rows = list(csv.DictReader(text.splitlines()))
    if len(rows) != 1:
        raise ValueError(f"expected exactly one normalized CSV row, found {len(rows)}")
    return rows[0]


def numeric(
    row: dict[str, str],
    field: str,
    errors: list[str],
    *,
    positive: bool = False,
) -> float | None:
    raw = row.get(field, "")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        errors.append(f"normalized metric {field} is absent or non-numeric")
        return None
    if not math.isfinite(value) or value < 0 or (positive and value <= 0):
        requirement = "positive" if positive else "non-negative"
        errors.append(f"normalized metric {field} is not finite and {requirement}")
        return None
    return value


def analyze(
    crosschain_summary: dict[str, Any],
    row: dict[str, str],
    latency: dict[str, Any],
    manager_log: str,
) -> dict[str, Any]:
    errors: list[str] = []
    validation = crosschain_summary.get("validation", {})
    crosschain = crosschain_summary.get("crosschain", {})
    native = crosschain_summary.get("native_nfs", [])
    expected = int(validation.get("expected_packets", 0))

    if not crosschain_summary.get("passed"):
        errors.append("cross-chain correctness/instrumentation audit failed")
    required_validation = {
        "passed": True,
        "expected_path_id": 4,
        "path_id": 4,
        "expected_hop_count": 4,
        "expected_hops": 4,
        "valid_packets": expected,
    }
    for field, value in required_validation.items():
        if validation.get(field) != value:
            errors.append(
                f"validation {field} is {validation.get(field)!r}, expected {value!r}"
            )
    if expected <= 0:
        errors.append("expected packet count must be positive")
    for field in ANOMALY_FIELDS:
        if int(validation.get(field, -1)) != 0:
            errors.append(f"validation anomaly {field} is non-zero")

    required_row = {
        "benchmark": "b4-combined",
        "variant": "direct_internal_handoff",
        "generator": "raw-af-packet-cross-port-correctness-probe",
        "correctness_pass": "true",
        "wrong_magic": "0",
        "wrong_path_id": "0",
        "wrong_hop_count": "0",
        "duplicates": "0",
        "out_of_order_packets": "0",
        "missing_sequence_numbers": "0",
        "malformed_packets": "0",
    }
    for field, value in required_row.items():
        if row.get(field) != value:
            errors.append(f"normalized field {field} is {row.get(field)!r}, expected {value!r}")

    offered = numeric(row, "offered_packets", errors, positive=True)
    received = numeric(row, "received_packets", errors, positive=True)
    valid = numeric(row, "valid_packets", errors, positive=True)
    loss = numeric(row, "loss_pct", errors)
    if offered != expected or received != expected or valid != expected:
        errors.append("normalized offered/received/valid packet counts are not exact")
    if loss != 0:
        errors.append("normalized loss is non-zero")
    for field in THROUGHPUT_FIELDS:
        numeric(row, field, errors, positive=True)
    for field in PERF_FIELDS:
        numeric(row, field, errors)

    samples = latency.get("latency_samples")
    if samples != expected:
        errors.append(f"latency sample count is {samples!r}, expected {expected}")
    percentiles: list[float] = []
    for field in (
        "latency_p50_us",
        "latency_p95_us",
        "latency_p99_us",
        "latency_p999_us",
    ):
        value = latency.get(field)
        if not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            errors.append(f"latency metric {field} is absent or invalid")
        else:
            percentiles.append(float(value))
    if len(percentiles) == 4 and percentiles != sorted(percentiles):
        errors.append("latency percentiles are not monotonic")

    records = json_records(manager_log)
    ports = latest_records(records, "port", ("rx_packets", "tx_packets"))
    if sorted(ports) != ["port0", "port1"]:
        errors.append(f"manager port record set is {sorted(ports)}, expected both ports")
    for port, stats in sorted(ports.items()):
        for field in PORT_FAILURE_FIELDS:
            if int(stats.get(field, -1)) != 0:
                errors.append(f"{port} failure counter {field} is non-zero or absent")
    if int(ports.get("port0", {}).get("tx_packets", 0)) < expected:
        errors.append("Port 0 TX count does not cover controlled traffic")
    if int(ports.get("port1", {}).get("rx_packets", 0)) < expected:
        errors.append("Port 1 RX count does not cover controlled traffic")

    onvm = latest_records(records, "onvm_nf", ("rx_packets", "tx_packets"))
    if sorted(onvm) != ["1", "2"]:
        errors.append(f"ONVM NF record set is {sorted(onvm)}, expected ['1', '2']")
    for nf_id, stats in sorted(onvm.items()):
        if int(stats.get("rx_packets", 0)) < expected:
            errors.append(f"ONVM NF {nf_id} RX does not cover controlled traffic")
        if int(stats.get("tx_packets", 0)) < expected:
            errors.append(f"ONVM NF {nf_id} TX does not cover controlled traffic")
        for field in ("rx_drops", "tx_drops"):
            if int(stats.get(field, -1)) != 0:
                errors.append(f"ONVM NF {nf_id} {field} is non-zero or absent")
        for field in ("rx_ring_depth", "tx_ring_depth"):
            if int(stats.get(field, -1)) < 0:
                errors.append(f"ONVM NF {nf_id} {field} is absent")

    if len(native) != 2:
        errors.append(f"native NF stats count is {len(native)}, expected 2")
    for stats in native:
        nf_id = stats.get("native_nf")
        for field in (
            "rx_ring_depth",
            "tx_ring_depth",
            "rx_ring_high_water",
            "tx_ring_high_water",
        ):
            if int(stats.get(field, -1)) < 0:
                errors.append(f"native NF {nf_id} {field} is absent")
    for field in (
        "a2o_depth",
        "o2a_depth",
        "a2o_ring_high_water",
        "o2a_ring_high_water",
    ):
        if int(crosschain.get(field, -1)) < 0:
            errors.append(f"cross-chain ring metric {field} is absent")
    if int(crosschain.get("o2a_ring_high_water", 0)) <= 0:
        errors.append("cross-chain O2A high-water mark did not observe traffic")

    ring_metrics = {
        "crosschain": {
            field: crosschain.get(field)
            for field in (
                "a2o_depth",
                "o2a_depth",
                "a2o_ring_high_water",
                "o2a_ring_high_water",
            )
        },
        "native": [
            {
                field: stats.get(field)
                for field in (
                    "native_nf",
                    "rx_ring_depth",
                    "tx_ring_depth",
                    "rx_ring_high_water",
                    "tx_ring_high_water",
                )
            }
            for stats in native
        ],
        "onvm": [
            {
                field: stats.get(field)
                for field in (
                    "onvm_nf",
                    "service",
                    "rx_ring_depth",
                    "tx_ring_depth",
                )
            }
            for _, stats in sorted(onvm.items())
        ],
    }
    return {
        "schema_version": 1,
        "passed": not errors,
        "errors": errors,
        "metric_names": {
            "latency": "end-to-end closed-loop latency",
            "throughput": "observed receive throughput",
        },
        "validation": validation,
        "normalized_result": row,
        "latency": latency,
        "port_stats": ports,
        "onvm_nf_stats": [stats for _, stats in sorted(onvm.items())],
        "native_nf_stats": native,
        "ring_metrics": ring_metrics,
        "crosschain": crosschain,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--crosschain-summary", type=Path, required=True)
    parser.add_argument("--csv", type=Path, required=True)
    parser.add_argument("--latency", type=Path, required=True)
    parser.add_argument("--manager-log", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    result = analyze(
        json.loads(args.crosschain_summary.read_text(encoding="utf-8")),
        parse_csv(args.csv.read_text(encoding="utf-8")),
        json.loads(args.latency.read_text(encoding="utf-8")),
        args.manager_log.read_text(encoding="utf-8", errors="replace"),
    )
    args.output.write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    if result["errors"]:
        for error in result["errors"]:
            print(f"combined benchmark audit: {error}")
        return 1
    print(f"B4 combined benchmark audit PASS: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
