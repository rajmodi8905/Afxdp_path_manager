#!/usr/bin/env python3
"""Evaluate strict topology and safety checks from a metadata snapshot."""

from __future__ import annotations

import argparse
import json
import pathlib
import re
from typing import Any


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("metadata", type=pathlib.Path)
    parser.add_argument("output", type=pathlib.Path)
    args = parser.parse_args()
    metadata = json.loads(args.metadata.read_text(encoding="utf-8"))
    config = metadata["configuration"]
    checks: list[dict[str, Any]] = []

    def record(name: str, passed: bool, detail: Any) -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail})

    expected_numa = {
        "DUT_AF_XDP": config.get("DUT_NUMA"),
        "DUT_DPDK": config.get("DUT_NUMA"),
        "GEN_AF_XDP": config.get("GEN_NUMA"),
        "GEN_DPDK": config.get("GEN_NUMA"),
    }
    expected_speed = int(config.get("BENCH_EXPECTED_LINK_MBPS", "100000"))
    for role, interface in metadata["interfaces"].items():
        name = interface["name"]
        record(f"{role}.exists", interface["exists"], name)
        record(f"{role}.pci", interface["pci_matches"], {
            "expected": interface["expected_pci"], "actual": interface["pci"]})
        record(f"{role}.numa", interface["numa_node"] == expected_numa[role], {
            "expected": expected_numa[role], "actual": interface["numa_node"]})
        record(f"{role}.link", interface["operstate"] == "up", interface["operstate"])
        ethtool = interface["ethtool"]
        speed_match = re.search(r"Speed:\s*(\d+)Mb/s", ethtool["stdout"])
        speed = int(speed_match.group(1)) if speed_match else None
        record(f"{role}.speed", ethtool["returncode"] == 0 and speed == expected_speed, {
            "expected_mbps": expected_speed, "actual_mbps": speed})
        record(f"{role}.fec_recorded", interface["fec"]["returncode"] == 0,
               interface["fec"]["stderr"])
        record(f"{role}.queues_recorded", interface["channels"]["returncode"] == 0,
               interface["channels"]["stderr"])
        record(f"{role}.irq_affinity_recorded", bool(interface["irq_affinity"]),
               len(interface["irq_affinity"]))
        record(f"{role}.counters_recorded", interface["statistics"]["returncode"] == 0,
               interface["statistics"]["stderr"])
        link_text = interface["link"]["stdout"]
        xdp_attached = bool(re.search(
            r"prog/xdp|xdp id|xdpdrv|xdpgeneric|xdpoffload", link_text))
        link_observed = interface["link"]["returncode"] == 0 and bool(link_text.strip())
        record(f"{role}.xdp_clean", link_observed and not xdp_attached,
               "inspection failed" if not link_observed else
               "attached" if xdp_attached else "none")

    node = config.get("DUT_NUMA")
    hugepage_path = (f"/sys/devices/system/node/node{node}/hugepages/"
                     "hugepages-2048kB")
    hp = metadata["hugepages"]["nodes"].get(hugepage_path, {})
    free = int(hp.get("free_hugepages") or -1)
    required = int(config.get("BENCH_MIN_FREE_HUGEPAGES_2M", "0"))
    record("hugepages.sufficient", free >= required,
           {"node": node, "free_2m": free, "minimum_free_2m": required})
    governors = metadata["cpu"]["governors"]
    record("cpu.governor_recorded", bool(governors), governors)
    record("cpu.smt_recorded", metadata["cpu"]["smt_active"] in {"0", "1"},
           metadata["cpu"]["smt_active"])
    record("processes.no_stale_benchmark", not metadata["stale_processes"],
           metadata["stale_processes"])

    failures = [entry["name"] for entry in checks if not entry["passed"]]
    report = {"passed": not failures, "failure_count": len(failures),
              "failures": failures, "checks": checks}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n",
                           encoding="utf-8")
    print(json.dumps(report, sort_keys=True))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
