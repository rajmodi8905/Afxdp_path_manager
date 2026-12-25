#!/usr/bin/env python3
"""Fail-closed audit for the instrumented DPDK-to-AF_XDP handoff."""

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


def latest_by(records: list[dict[str, Any]], key: str) -> dict[str, Any]:
    if not records:
        return {}
    return max(records, key=lambda record: int(record.get(key, 0)))


def latest_nfs(records: list[dict[str, Any]], identity: str) -> dict[int, dict[str, Any]]:
    latest: dict[int, dict[str, Any]] = {}
    for record in records:
        if identity not in record:
            continue
        nf_id = int(record[identity])
        previous = latest.get(nf_id)
        if previous is None or int(record.get("benchmark_packets", 0)) >= int(
                previous.get("benchmark_packets", 0)):
            latest[nf_id] = record
    return latest


def parse_onvm_finals(texts: list[str]) -> dict[str, dict[str, int]]:
    found: dict[str, dict[str, int]] = {}
    pattern = re.compile(
        r"AMMA_BENCH_FINAL nf=(simple_forward|bridge) "
        r"benchmark_packets=(\d+) hop_failures=(\d+)"
    )
    for text in texts:
        for name, packets, failures in pattern.findall(text):
            found[name] = {
                "benchmark_packets": int(packets),
                "hop_failures": int(failures),
            }
    return found


def manager_children(text: str, manager_pid: int) -> list[str]:
    result: list[str] = []
    for line in text.splitlines():
        fields = line.strip().split(maxsplit=3)
        if len(fields) >= 3 and fields[0].isdigit() and fields[1].isdigit():
            if int(fields[1]) == manager_pid:
                result.append(line.strip())
    return result


def analyze(
    log_text: str,
    validation: dict[str, Any],
    nf_logs: list[str],
    manager_pid: int,
    process_snapshots: list[str],
    route_before: str,
    route_after: str,
    port_links: list[str],
) -> dict[str, Any]:
    errors: list[str] = []
    records = json_records(log_text)
    info = build_info(log_text)
    expected = int(validation.get("expected_packets", 0))
    frame_size = int(validation.get("frame_size", 0))
    payload_bytes = expected * max(frame_size - 4, 0)

    for key, value in {
        "benchmark_mode": "combined",
        "native_chain_length": "2",
        "onvm_chain_length": "2",
    }.items():
        if info.get(key) != value:
            errors.append(f"build info {key} is {info.get(key)!r}, expected {value!r}")
    if info.get("port0") in (None, "disabled") or info.get("port1") in (None, "disabled"):
        errors.append("both physical ports must be enabled")

    if not validation.get("passed") or expected <= 0:
        errors.append("strict sequence/path/hop validation failed")
    if int(validation.get("valid_packets", -1)) != expected:
        errors.append("final receive count does not equal offered count")
    if int(validation.get("expected_hops", -1)) != 4:
        errors.append("validation does not require exactly four NF hops")

    cross = latest_by(
        [record for record in records if record.get("crosschain_ready")],
        "handoff_packets",
    )
    required_cross = {
        "mode": "o2a",
        "handoff_mechanism": "zero-copy",
        "afxdp_to_dpdk_mechanism": "zero-copy-umem-frame-as-mbuf",
        "dpdk_to_afxdp_mechanism": "zero-copy-mbuf-frame-as-umem",
        "handoff_descriptor_conversion": True,
        "afxdp_to_dpdk_handoffs": 0,
        "handoff_copy_packets": 0,
        "handoff_copy_bytes": 0,
        "unsupported_mbuf": 0,
        "handoff_failures": 0,
        "handoff_ring_full": 0,
        "handoff_no_buffer": 0,
        "benchmark_dpdk_to_afxdp_handoffs": expected,
        "benchmark_afxdp_to_dpdk_handoffs": 0,
        "benchmark_handoff_packets": expected,
        "benchmark_handoff_bytes": payload_bytes,
        "benchmark_handoff_copy_packets": 0,
        "benchmark_handoff_copy_bytes": 0,
        "a2o_enqueued": 0,
        "a2o_dequeued": 0,
    }
    for key, value in required_cross.items():
        if cross.get(key) != value:
            errors.append(f"cross-chain {key} is {cross.get(key)!r}, expected {value!r}")

    aggregate_packets = int(cross.get("handoff_packets", -1))
    aggregate_bytes = int(cross.get("handoff_bytes", -1))
    aggregate_checks = {
        "dpdk_to_afxdp_handoffs": aggregate_packets,
        "handoff_zero_copy_packets": aggregate_packets,
        "handoff_batch_packets": aggregate_packets,
        "o2a_enqueued": aggregate_packets,
        "o2a_dequeued": aggregate_packets,
    }
    if aggregate_packets < expected or aggregate_bytes < payload_bytes:
        errors.append("aggregate handoff counters do not cover controlled traffic")
    for key, value in aggregate_checks.items():
        if int(cross.get(key, -1)) != value:
            errors.append(f"aggregate cross-chain conservation failed for {key}")
    batches = int(cross.get("handoff_batch_count", 0))
    if not 1 <= batches <= aggregate_packets:
        errors.append("handoff batch count is outside the valid completed-packet range")
    # Older copy-mode manifests included this retired diagnostic. Keep auditing
    # a real historical value without requiring it from the current manager.
    if int(cross.get("o2a_frame_reserve_blocked", 0)) != 0:
        errors.append("historical cross-chain frame reserve blocked")
    for key in (
        "a2o_ring_full", "a2o_desc_exhausted", "a2o_mbuf_exhausted",
        "a2o_import_drops", "o2a_ring_full", "o2a_desc_exhausted",
        "o2a_frame_exhausted",
        "o2a_import_drops", "malformed_desc", "wrong_owner_slice",
        "hop_guard_rejects",
    ):
        if int(cross.get(key, 0)) != 0:
            errors.append(f"cross-chain diagnostic {key} is non-zero")

    native = latest_nfs(records, "native_nf")
    if sorted(native) != [0, 1]:
        errors.append(f"native NF set is {sorted(native)}, expected [0, 1]")
    for nf_id, stats in sorted(native.items()):
        if int(stats.get("benchmark_packets", -1)) != expected:
            errors.append(f"native NF {nf_id} benchmark count is not exact")
        for key in ("benchmark_hop_failures", "drops", "rx_ring_full", "tx_ring_full"):
            if int(stats.get(key, 0)) != 0:
                errors.append(f"native NF {nf_id} {key} is non-zero")

    onvm = parse_onvm_finals(nf_logs)
    if sorted(onvm) != ["bridge", "simple_forward"]:
        errors.append("ONVM final benchmark records are incomplete")
    for name, stats in sorted(onvm.items()):
        if stats["benchmark_packets"] != expected:
            errors.append(f"ONVM {name} benchmark count is not exact")
        if stats["hop_failures"] != 0:
            errors.append(f"ONVM {name} reported hop failures")

    child_sets = [manager_children(text, manager_pid) for text in process_snapshots]
    for index, children in enumerate(child_sets):
        if len(children) != 2:
            errors.append(f"process snapshot {index} has {len(children)} manager children")
        joined = " ".join(children)
        if "simple_forward" not in joined or "bridge" not in joined:
            errors.append(f"process snapshot {index} lacks both ONVM NFs")

    if route_before != route_after:
        errors.append("default route changed during the run")
    xdp_pattern = re.compile(r"prog/xdp|xdp id|xdpdrv|xdpgeneric|xdpoffload")
    if len(port_links) != 2 or any(not xdp_pattern.search(text) for text in port_links):
        errors.append("both benchmark ports must have live XDP attachments")

    return {
        "schema_version": 1,
        "passed": not errors,
        "errors": errors,
        "build_info": info,
        "validation": validation,
        "crosschain": cross,
        "native_nfs": [native[key] for key in sorted(native)],
        "onvm_nfs": onvm,
        "process_snapshots": child_sets,
        "default_route_unchanged": route_before == route_after,
        "mechanism_conclusion": (
            "zero copy with descriptor conversion: the packet's own UMEM "
            "frame crosses as an mbuf; no payload copy"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--validation", type=Path, required=True)
    parser.add_argument("--nf-log", type=Path, action="append", required=True)
    parser.add_argument("--manager-pid", type=int, required=True)
    parser.add_argument("--process-snapshot", type=Path, action="append", required=True)
    parser.add_argument("--route-before", type=Path, required=True)
    parser.add_argument("--route-after", type=Path, required=True)
    parser.add_argument("--port-link", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    result = analyze(
        args.log.read_text(encoding="utf-8", errors="replace"),
        json.loads(args.validation.read_text(encoding="utf-8")),
        [path.read_text(encoding="utf-8", errors="replace") for path in args.nf_log],
        args.manager_pid,
        [path.read_text(encoding="utf-8", errors="replace")
         for path in args.process_snapshot],
        args.route_before.read_text(encoding="utf-8"),
        args.route_after.read_text(encoding="utf-8"),
        [path.read_text(encoding="utf-8", errors="replace") for path in args.port_link],
    )
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n",
                           encoding="utf-8")
    if result["errors"]:
        for error in result["errors"]:
            print(f"cross-chain audit: {error}")
        return 1
    print(f"cross-chain instrumentation audit PASS: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
