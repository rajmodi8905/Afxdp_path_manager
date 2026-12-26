#!/usr/bin/env python3
"""Fail-closed audit for the pristine OpenNetVM two-NF baseline."""

from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path
from typing import Any

ONVM_REPOSITORY = "https://github.com/sdnfv/openNetVM.git"
ONVM_COMMIT = "61ce33a4ca6d3d7662bb091bdd8bcfc9a61c792d"
DPDK_REPOSITORY = "https://github.com/DPDK/dpdk.git"
DPDK_COMMIT = "e2a234488854fdeee267a2aa582aa082fce01d6e"
RSS_SHIM_SHA256 = "9aa75e61f7c0557bd0a06bff8b9ea523de45bd5591465d31d937a98e6ab01d1c"


def parse_raw_stats(text: str) -> dict[int, dict[str, Any]]:
    latest: dict[int, dict[str, Any]] = {}
    for row in csv.reader(text.splitlines()):
        if len(row) < 24 or row[1].strip() != "amma_l2fwd":
            continue
        try:
            service = int(row[3])
            record = {
                "tag": row[1].strip(),
                "instance_id": int(row[2]),
                "service_id": service,
                "core": int(row[4]),
                "rx": int(row[8]),
                "tx": int(row[9]),
                "rx_drop": int(row[12]),
                "tx_drop": int(row[13]),
                "act_out": int(row[16]),
                "act_tonf": int(row[17]),
                "act_drop": int(row[18]),
            }
        except (ValueError, IndexError):
            continue
        previous = latest.get(service)
        if previous is None or record["rx"] >= previous["rx"]:
            latest[service] = record
    return latest


def parse_nf_final(text: str) -> dict[str, Any] | None:
    matches = re.findall(
        r"AMMA_NF_FINAL mode=(next|out) destination=(\d+) packets=(\d+) "
        r"benchmark_packets=(\d+) hop_failures=(\d+)",
        text,
    )
    if not matches:
        return None
    mode, destination, packets, benchmark_packets, hop_failures = matches[-1]
    return {
        "mode": mode,
        "destination": int(destination),
        "packets": int(packets),
        "benchmark_packets": int(benchmark_packets),
        "hop_failures": int(hop_failures),
    }


def analyze(
    manifest: dict[str, Any],
    validation: dict[str, Any],
    manager_log: str,
    nf_logs: list[str],
    process_snapshots: list[str],
    expected_packets: int,
    route_before: str,
    route_after: str,
    port_links: list[str],
) -> dict[str, Any]:
    errors: list[str] = []
    onvm = manifest.get("open_netvm", {})
    dpdk = manifest.get("dpdk", {})

    checks = {
        "OpenNetVM repository": (onvm.get("repository"), ONVM_REPOSITORY),
        "OpenNetVM commit": (onvm.get("commit"), ONVM_COMMIT),
        "OpenNetVM HEAD": (onvm.get("head"), ONVM_COMMIT),
        "DPDK repository": (dpdk.get("repository"), DPDK_REPOSITORY),
        "DPDK commit": (dpdk.get("commit"), DPDK_COMMIT),
        "DPDK HEAD": (dpdk.get("head"), DPDK_COMMIT),
        "patch state": (
            manifest.get("patch_state"), "clean (no upstream source patches)"
        ),
        "benchmark NF location": (
            manifest.get("benchmark_nf_location"), "external to upstream checkout"
        ),
        "dependency installation": (manifest.get("dependency_installation"), False),
        "mlx5 PMD": (dpdk.get("mlx5_pmd"), True),
        "OpenNetVM status": (onvm.get("status_porcelain"), ""),
        "DPDK status": (dpdk.get("status_porcelain"), ""),
    }
    for label, (actual, expected) in checks.items():
        if actual != expected:
            errors.append(f"{label} is {actual!r}, expected {expected!r}")

    shims = manifest.get("compatibility_shims", [])
    if len(shims) != 1:
        errors.append("exactly one initialization compatibility shim is required")
    else:
        shim = shims[0]
        if shim.get("name") != "mlx5_rss_key_length":
            errors.append("unexpected compatibility shim")
        if shim.get("scope") != "rte_eth_dev_configure initialization only":
            errors.append("mlx5 compatibility shim exceeds initialization scope")
        if shim.get("source_sha256") != RSS_SHIM_SHA256:
            errors.append("mlx5 compatibility shim checksum is invalid")

    if not validation.get("passed"):
        errors.append("strict sequence/path/hop validation failed")
    if int(validation.get("expected_packets", -1)) != expected_packets:
        errors.append("validation expected-packet count differs from runner")
    if int(validation.get("valid_packets", 0)) < expected_packets:
        errors.append("not every offered packet returned valid")

    stats = parse_raw_stats(manager_log)
    if sorted(stats) != [1, 2]:
        errors.append(f"manager observed services {sorted(stats)}, expected [1, 2]")
    for service in (1, 2):
        record = stats.get(service, {})
        if int(record.get("rx", 0)) < expected_packets:
            errors.append(f"service {service} RX does not cover offered packets")
        if int(record.get("tx", 0)) < expected_packets:
            errors.append(f"service {service} TX does not cover offered packets")
        for key in ("rx_drop", "tx_drop", "act_drop"):
            if int(record.get(key, 0)) != 0:
                errors.append(f"service {service} {key} is non-zero")
    if stats.get(1, {}).get("act_tonf", 0) < expected_packets:
        errors.append("service 1 did not forward every packet to service 2")
    if stats.get(2, {}).get("act_out", 0) < expected_packets:
        errors.append("service 2 did not output every packet to the NIC")

    finals = [parse_nf_final(text) for text in nf_logs]
    if any(item is None for item in finals):
        errors.append("one or more NF final counter records are missing")
    else:
        assert all(item is not None for item in finals)
        modes = sorted(item["mode"] for item in finals if item is not None)
        if modes != ["next", "out"]:
            errors.append(f"NF modes are {modes}, expected next and out")
        for item in finals:
            assert item is not None
            if item["benchmark_packets"] < expected_packets:
                errors.append(f"{item['mode']} NF did not process every benchmark packet")
            if item["hop_failures"] != 0:
                errors.append(f"{item['mode']} NF reported hop failures")

    for index, snapshot in enumerate(process_snapshots):
        manager_count = snapshot.count("/onvm/onvm_mgr/build/onvm_mgr")
        nf_lines = [
            line for line in snapshot.splitlines()
            if "amma_onvm_l2fwd" in line and "--proc-type=secondary" in line
        ]
        if manager_count != 1:
            errors.append(f"process snapshot {index} has {manager_count} managers")
        if len(nf_lines) != 2:
            errors.append(f"process snapshot {index} has {len(nf_lines)} secondary NFs")
        if not any("--next-service 2" in line for line in nf_lines):
            errors.append(f"process snapshot {index} lacks service-1 next hop")
        if not any("--out-port 0" in line for line in nf_lines):
            errors.append(f"process snapshot {index} lacks service-2 NIC output")

    if route_before != route_after:
        errors.append("default route changed during run")
    xdp_pattern = re.compile(r"prog/xdp|xdp id|xdpdrv|xdpgeneric|xdpoffload")
    if any(xdp_pattern.search(text) for text in port_links):
        errors.append("an XDP program was attached during the DPDK/OpenNetVM run")

    return {
        "schema_version": 1,
        "passed": not errors,
        "errors": errors,
        "source_build": manifest,
        "validation": validation,
        "manager_services": [stats[key] for key in sorted(stats)],
        "nf_final": finals,
        "process_snapshot_count": len(process_snapshots),
        "default_route_unchanged": route_before == route_after,
        "xdp_attached_during_run": any(xdp_pattern.search(text) for text in port_links),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--validation", type=Path, required=True)
    parser.add_argument("--manager-log", type=Path, required=True)
    parser.add_argument("--nf-log", type=Path, action="append", required=True)
    parser.add_argument("--process-snapshot", type=Path, action="append", required=True)
    parser.add_argument("--expected-packets", type=int, required=True)
    parser.add_argument("--route-before", type=Path, required=True)
    parser.add_argument("--route-after", type=Path, required=True)
    parser.add_argument("--port-link", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    load = lambda path: json.loads(path.read_text(encoding="utf-8"))
    result = analyze(
        load(args.manifest),
        load(args.validation),
        args.manager_log.read_text(encoding="utf-8", errors="replace"),
        [path.read_text(encoding="utf-8", errors="replace") for path in args.nf_log],
        [path.read_text(encoding="utf-8", errors="replace")
         for path in args.process_snapshot],
        args.expected_packets,
        args.route_before.read_text(encoding="utf-8"),
        args.route_after.read_text(encoding="utf-8"),
        [path.read_text(encoding="utf-8", errors="replace") for path in args.port_link],
    )
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n",
                           encoding="utf-8")
    if result["errors"]:
        for error in result["errors"]:
            print(f"open-netvm audit: {error}")
        return 1
    print(f"pristine OpenNetVM audit PASS: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
