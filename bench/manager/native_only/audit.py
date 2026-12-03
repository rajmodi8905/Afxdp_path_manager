#!/usr/bin/env python3
"""Validate native-only manager counters and absence of ONVM-side work."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


FORBIDDEN_LOG_MARKERS = (
    "ONVM compatibility RX thread",
    "ONVM compatibility TX thread",
    "ONVM control plane ready",
    "Combined DPDK wrapper initialized",
    '"port":"port1"',
    '"onvm_nf":',
)


def json_records(text: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            records.append(value)
    return records


def build_info(text: str) -> dict[str, str]:
    start = text.rfind("AFXDP_BUILD_INFO_BEGIN")
    end = text.find("AFXDP_BUILD_INFO_END", start)
    if start < 0 or end < 0:
        raise ValueError("manager build-info block is absent")
    result: dict[str, str] = {}
    for line in text[start:end].splitlines()[1:]:
        if "=" in line:
            key, value = line.split("=", 1)
            result[key] = value
    return result


def child_processes(snapshot: Path, manager_pid: int) -> list[dict[str, Any]]:
    children: list[dict[str, Any]] = []
    for raw in snapshot.read_text(encoding="utf-8").splitlines():
        fields = raw.strip().split(maxsplit=3)
        if len(fields) < 3 or not fields[0].isdigit() or not fields[1].isdigit():
            continue
        if int(fields[1]) == manager_pid:
            children.append({
                "pid": int(fields[0]),
                "comm": fields[2],
                "args": fields[3] if len(fields) == 4 else "",
                "snapshot": str(snapshot),
            })
    return children


def latest_by_counter(records: list[dict[str, Any]], key: str) -> dict[str, Any]:
    if not records:
        raise ValueError(f"no {key} records found")
    return max(records, key=lambda record: int(record.get(key, 0)))


def analyze(
    log_text: str,
    validation: dict[str, Any],
    expected_native_nfs: int,
    manager_pid: int,
    snapshots: list[Path],
) -> dict[str, Any]:
    errors: list[str] = []
    info = build_info(log_text)
    records = json_records(log_text)
    audits = [record for record in records if record.get("native_only_audit")]
    port0 = [record for record in records if record.get("port") == "port0"]
    port1 = [record for record in records if record.get("port") == "port1"]
    native = [record for record in records if "native_nf" in record]

    if info.get("benchmark_mode") != "native-only":
        errors.append("build info does not identify native-only mode")
    if info.get("port1") != "disabled":
        errors.append("build info does not disable Port 1")
    if info.get("onvm_chain_length") != "0":
        errors.append("build info reports non-zero ONVM chain length")
    for marker in FORBIDDEN_LOG_MARKERS:
        if marker in log_text:
            errors.append(f"forbidden ONVM/Port 1 activity marker: {marker}")
    if port1:
        errors.append("Port 1 workload counters were emitted")

    if not audits:
        errors.append("native-only worker audit is absent")
        audit: dict[str, Any] = {}
    else:
        audit = audits[-1]
        expected_zero = (
            "port1_rx_workers",
            "port1_tx_workers",
            "port1_rx_worker_cpu_ns",
            "port1_tx_worker_cpu_ns",
            "onvm_nf_processes",
        )
        if not audit.get("passed"):
            errors.append("manager native-only invariant failed")
        if audit.get("port1_enabled") is not False:
            errors.append("manager audit reports Port 1 enabled")
        if audit.get("port1_workload_counters_present") is not False:
            errors.append("manager audit reports Port 1 counters")
        if audit.get("onvm_control_initialized") is not False:
            errors.append("manager audit reports initialized ONVM control")
        for field in expected_zero:
            if audit.get(field) != 0:
                errors.append(f"manager audit {field} is not zero")
        if audit.get("native_nf_instances") != expected_native_nfs:
            errors.append("manager audit native NF count mismatch")

    expected_packets = int(validation.get("expected_packets", 0))
    if not validation.get("passed") or expected_packets <= 0:
        errors.append("strict sequence/path/hop validation failed")

    try:
        socket_stats = latest_by_counter(port0, "rx_packets")
    except ValueError as error:
        errors.append(str(error))
        socket_stats = {}
    if int(socket_stats.get("rx_packets", 0)) < expected_packets:
        errors.append("Port 0 did not receive every offered benchmark packet")
    if int(socket_stats.get("tx_packets", 0)) < expected_packets:
        errors.append("Port 0 did not transmit every offered benchmark packet")
    for field in (
        "rx_dropped", "tx_dropped", "fill_exhausted", "allocator_exhausted",
        "holder_exhausted", "invalid_frame_returns", "duplicate_frame_returns",
        "wrong_slice_returns", "illegal_frame_transitions",
    ):
        if int(socket_stats.get(field, 0)) != 0:
            errors.append(f"Port 0 {field} is non-zero")

    latest_native: dict[int, dict[str, Any]] = {}
    for record in native:
        nf_id = int(record["native_nf"])
        if nf_id not in latest_native or int(record.get("rx_packets", 0)) >= int(
            latest_native[nf_id].get("rx_packets", 0)
        ):
            latest_native[nf_id] = record
    if len(latest_native) != expected_native_nfs:
        errors.append("native NF counter count mismatch")
    for nf_id, stats in sorted(latest_native.items()):
        if int(stats.get("rx_packets", 0)) < expected_packets:
            errors.append(f"native NF {nf_id} RX count is incomplete")
        if int(stats.get("tx_packets", 0)) < expected_packets:
            errors.append(f"native NF {nf_id} TX count is incomplete")
        for field in ("drops", "rx_ring_full", "tx_ring_full"):
            if int(stats.get(field, 0)) != 0:
                errors.append(f"native NF {nf_id} {field} is non-zero")
        for field in ("rx_ring_high_water", "tx_ring_high_water"):
            if field not in stats:
                errors.append(f"native NF {nf_id} lacks {field}")

    children: list[dict[str, Any]] = []
    for snapshot in snapshots:
        children.extend(child_processes(snapshot, manager_pid))
    if children:
        errors.append("manager spawned child processes in native-only mode")

    return {
        "passed": not errors,
        "errors": errors,
        "manager_pid": manager_pid,
        "build_info": info,
        "worker_audit": audit,
        "port0": socket_stats,
        "native_nfs": [latest_native[key] for key in sorted(latest_native)],
        "port1_counter_records": len(port1),
        "manager_children": children,
        "validation": validation,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--validation", type=Path, required=True)
    parser.add_argument("--manager-pid", type=int, required=True)
    parser.add_argument("--process-snapshot", type=Path, action="append", default=[])
    parser.add_argument("--expected-native-nfs", type=int, default=1)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    result = analyze(
        args.log.read_text(encoding="utf-8"),
        json.loads(args.validation.read_text(encoding="utf-8")),
        args.expected_native_nfs,
        args.manager_pid,
        args.process_snapshot,
    )
    args.output.write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    if not result["passed"]:
        for error in result["errors"]:
            print(f"native-only audit: {error}")
        return 1
    print(f"native-only audit PASS: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
