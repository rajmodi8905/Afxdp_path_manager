#!/usr/bin/env python3
"""Validate the combined manager ONVM-only datapath and isolation contract."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any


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


def children(snapshot: Path, manager_pid: int) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for raw in snapshot.read_text(encoding="utf-8").splitlines():
        fields = raw.strip().split(maxsplit=3)
        if len(fields) < 3 or not fields[0].isdigit() or not fields[1].isdigit():
            continue
        if int(fields[1]) == manager_pid:
            found.append({
                "pid": int(fields[0]),
                "comm": fields[2],
                "args": fields[3] if len(fields) == 4 else "",
                "snapshot": str(snapshot),
            })
    return found


def latest(records: list[dict[str, Any]], counter: str) -> dict[str, Any]:
    if not records:
        raise ValueError(f"no records containing {counter}")
    return max(records, key=lambda record: int(record.get(counter, 0)))


def analyze(
    log_text: str,
    validation: dict[str, Any],
    manager_pid: int,
    snapshots: list[Path],
    port0_link_text: str,
    expected_nfs: int,
) -> dict[str, Any]:
    errors: list[str] = []
    info = build_info(log_text)
    records = json_records(log_text)
    audits = [record for record in records if record.get("onvm_only_audit")]
    port0 = [record for record in records if record.get("port") == "port0"]
    port1 = [record for record in records if record.get("port") == "port1"]
    native = [record for record in records if "native_nf" in record]
    onvm = [record for record in records if "onvm_nf" in record]

    expected_info = {
        "benchmark_mode": "onvm-only",
        "port0": "disabled",
        "native_chain_length": "0",
        "onvm_chain_length": str(expected_nfs),
    }
    for key, expected in expected_info.items():
        if info.get(key) != expected:
            errors.append(f"build info {key} is {info.get(key)!r}, expected {expected!r}")
    if info.get("port1") in (None, "disabled"):
        errors.append("build info does not enable Port 1")
    if port0:
        errors.append("Port 0 workload counters were emitted")
    if native or "Native NF " in log_text or "Native endpoint-direct" in log_text:
        errors.append("native NF work was observed")
    if re.search(r"(?:prog/xdp|xdp id|xdpdrv|xdpgeneric|xdpoffload)", port0_link_text):
        errors.append("Port 0 acquired an XDP attachment")

    if not audits:
        errors.append("ONVM-only worker audit is absent")
        audit: dict[str, Any] = {}
    else:
        audit = audits[-1]
        if not audit.get("passed"):
            errors.append("manager ONVM-only invariant failed")
        expected_audit = {
            "port0_enabled": False,
            "port0_workload_counters_present": False,
            "native_rx_workers": 0,
            "native_tx_workers": 0,
            "native_nf_instances": 0,
            "native_worker_cpu_ns": 0,
            "port1_enabled": True,
            "port1_rx_workers": 1,
            "port1_tx_workers": 1,
            "onvm_control_initialized": True,
            "onvm_nf_processes": expected_nfs,
        }
        for key, expected in expected_audit.items():
            if audit.get(key) != expected:
                errors.append(f"worker audit {key} is {audit.get(key)!r}, expected {expected!r}")

    expected_packets = int(validation.get("expected_packets", 0))
    if not validation.get("passed") or expected_packets <= 0:
        errors.append("strict sequence/path/hop validation failed")

    try:
        socket_stats = latest(port1, "rx_packets")
    except ValueError as error:
        errors.append(str(error))
        socket_stats = {}
    # Zero copy: every Port 1 packet crosses into ONVM and back out as its own
    # UMEM frame; the copy counters must stay at zero.
    for field in ("rx_packets", "tx_packets", "zc_rx_packets", "zc_tx_packets"):
        if int(socket_stats.get(field, 0)) < expected_packets:
            errors.append(f"Port 1 {field} did not cover every offered benchmark packet")
    for left, right in (("rx_packets", "zc_rx_packets"), ("tx_packets", "zc_tx_packets")):
        if int(socket_stats.get(left, -1)) != int(socket_stats.get(right, -2)):
            errors.append(f"Port 1 {left} and {right} differ")
    for field in (
        "copy_rx_packets", "copy_tx_packets", "unsupported_mbuf",
        "rx_dropped", "tx_dropped", "copy_rx_failures", "copy_tx_failures",
        "fill_exhausted", "allocator_exhausted", "mbuf_exhausted",
        "invalid_frame_returns", "duplicate_frame_returns",
        "wrong_slice_returns", "illegal_frame_transitions",
    ):
        if int(socket_stats.get(field, 0)) != 0:
            errors.append(f"Port 1 {field} is non-zero")

    latest_services: dict[int, dict[str, Any]] = {}
    for record in onvm:
        service = int(record.get("service", 0))
        previous = latest_services.get(service)
        if previous is None or int(record.get("rx_packets", 0)) >= int(previous.get("rx_packets", 0)):
            latest_services[service] = record
    if sorted(latest_services) != list(range(1, expected_nfs + 1)):
        errors.append("ONVM service counter set does not match the requested chain")
    for service, stats in sorted(latest_services.items()):
        for field in ("rx_packets", "tx_packets"):
            if int(stats.get(field, 0)) < expected_packets:
                errors.append(f"ONVM service {service} {field} is incomplete")
        for field in ("rx_drops", "tx_drops"):
            if int(stats.get(field, 0)) != 0:
                errors.append(f"ONVM service {service} {field} is non-zero")

    process_sets = [children(snapshot, manager_pid) for snapshot in snapshots]
    for snapshot, process_set in zip(snapshots, process_sets):
        if len(process_set) != expected_nfs:
            errors.append(f"{snapshot} has {len(process_set)} manager children, expected {expected_nfs}")
            continue
        args = " ".join(process["args"] for process in process_set)
        if "simple_forward" not in args or "bridge" not in args:
            errors.append(f"{snapshot} does not show both required ONVM NF executables")
        if any("--proc-type=secondary" not in process["args"] for process in process_set):
            errors.append(f"{snapshot} contains a non-secondary manager child")

    return {
        "passed": not errors,
        "errors": errors,
        "manager_pid": manager_pid,
        "build_info": info,
        "worker_audit": audit,
        "port0_xdp_attached": bool(re.search(
            r"(?:prog/xdp|xdp id|xdpdrv|xdpgeneric|xdpoffload)", port0_link_text
        )),
        "port0_counter_records": len(port0),
        "native_counter_records": len(native),
        "port1": socket_stats,
        "onvm_services": [latest_services[key] for key in sorted(latest_services)],
        "manager_children": process_sets,
        "validation": validation,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--validation", type=Path, required=True)
    parser.add_argument("--manager-pid", type=int, required=True)
    parser.add_argument("--process-snapshot", type=Path, action="append", default=[])
    parser.add_argument("--port0-link", type=Path, required=True)
    parser.add_argument("--expected-nfs", type=int, default=2)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    result = analyze(
        args.log.read_text(encoding="utf-8"),
        json.loads(args.validation.read_text(encoding="utf-8")),
        args.manager_pid,
        args.process_snapshot,
        args.port0_link.read_text(encoding="utf-8"),
        args.expected_nfs,
    )
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if not result["passed"]:
        for error in result["errors"]:
            print(f"onvm-only audit: {error}")
        return 1
    print(f"onvm-only audit PASS: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
