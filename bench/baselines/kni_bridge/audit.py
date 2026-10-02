#!/usr/bin/env python3
"""Fail-closed audit for the DPDK 20.05 KNI compatibility gate."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
from pathlib import Path
from typing import Any

SOURCE_SHA = "e2a234488854fdeee267a2aa582aa082fce01d6e"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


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


def analyze(
    manifest: dict[str, Any],
    app_log: str,
    before: dict[str, int],
    after: dict[str, int],
    interface: list[dict[str, Any]],
    module_state: dict[str, Any],
    route_before: str,
    route_after: str,
    patch_sha256: str,
) -> dict[str, Any]:
    errors: list[str] = []
    if manifest.get("dpdk_version") != "20.05.0":
        errors.append("build did not use DPDK 20.05.0")
    if manifest.get("source_sha") != SOURCE_SHA:
        errors.append("build source SHA is not the pristine DPDK v20.05 pin")
    if manifest.get("compatibility_scope") != "kernel-api-only":
        errors.append("patch scope is not kernel-api-only")
    if manifest.get("kernel_release") != platform.release():
        errors.append("module was built for a different kernel")
    patch = manifest.get("patch", {})
    if patch.get("sha256") != patch_sha256:
        errors.append("recorded compatibility patch checksum does not match")
    vermagic = str(manifest.get("module", {}).get("vermagic", ""))
    if not vermagic.startswith(platform.release() + " "):
        errors.append("module vermagic does not match the running kernel")

    records = json_records(app_log)
    ready = [record for record in records if record.get("kni_ready")]
    sent = [
        record
        for record in records
        if record.get("userspace_to_kernel_packets") == 1
    ]
    if len(ready) != 1 or ready[0].get("interface") != "amma_kni0":
        errors.append("userspace KNI readiness record is missing")
    if len(sent) != 1:
        errors.append("controlled userspace KNI enqueue record is missing")
    elif sent[0].get("ether_type") != "0x88b5":
        errors.append("controlled packet EtherType is wrong")

    if not module_state.get("loaded") or module_state.get("name") != "rte_kni":
        errors.append("rte_kni module was not loaded during acceptance")
    if len(interface) != 1:
        errors.append("KNI netdev snapshot is missing or ambiguous")
    elif interface[0].get("ifname") != "amma_kni0":
        errors.append("unexpected KNI netdev name")
    elif interface[0].get("operstate") not in ("UP", "UNKNOWN"):
        errors.append("KNI netdev was not operational")

    counter_delta: dict[str, int] = {}
    for field in ("rx_packets", "rx_bytes", "rx_dropped"):
        try:
            counter_delta[field] = int(after[field]) - int(before[field])
        except (KeyError, TypeError, ValueError):
            errors.append(f"KNI counter {field} is absent")
    if counter_delta.get("rx_packets", 0) < 1:
        errors.append("kernel KNI RX counter did not observe the controlled packet")
    if counter_delta.get("rx_bytes", 0) < 60:
        errors.append("kernel KNI RX bytes did not observe the controlled frame")
    if any(value < 0 for value in counter_delta.values()):
        errors.append("a kernel KNI counter decreased")

    if route_before != route_after:
        errors.append("default route changed during KNI acceptance")

    return {
        "schema_version": 1,
        "passed": not errors,
        "errors": errors,
        "path": [
            "DPDK userspace",
            "rte_kni",
            "Linux KNI netdev",
        ],
        "visibility_evidence": "kernel netdev RX packet and byte counters",
        "manifest": manifest,
        "app_records": records,
        "counter_before": before,
        "counter_after": after,
        "counter_delta": counter_delta,
        "drop_counter_interpretation": (
            "diagnostic only for Stage 13 compatibility; retained for Stage 14"
        ),
        "interface": interface,
        "module_state": module_state,
        "default_route_unchanged": route_before == route_after,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--app-log", type=Path, required=True)
    parser.add_argument("--counter-before", type=Path, required=True)
    parser.add_argument("--counter-after", type=Path, required=True)
    parser.add_argument("--interface", type=Path, required=True)
    parser.add_argument("--module-state", type=Path, required=True)
    parser.add_argument("--route-before", type=Path, required=True)
    parser.add_argument("--route-after", type=Path, required=True)
    parser.add_argument("--patch", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    result = analyze(
        json.loads(args.manifest.read_text(encoding="utf-8")),
        args.app_log.read_text(encoding="utf-8", errors="replace"),
        json.loads(args.counter_before.read_text(encoding="utf-8")),
        json.loads(args.counter_after.read_text(encoding="utf-8")),
        json.loads(args.interface.read_text(encoding="utf-8")),
        json.loads(args.module_state.read_text(encoding="utf-8")),
        args.route_before.read_text(encoding="utf-8"),
        args.route_after.read_text(encoding="utf-8"),
        sha256(args.patch),
    )
    args.output.write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    if result["errors"]:
        for error in result["errors"]:
            print(f"KNI compatibility audit: {error}")
        return 1
    print(f"KNI compatibility audit PASS: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
