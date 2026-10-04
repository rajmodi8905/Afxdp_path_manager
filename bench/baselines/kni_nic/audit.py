#!/usr/bin/env python3
"""Fail-closed audit for the KNI + kernel + physical NIC baseline."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

RECIRC_PATH = 10
FINAL_PATH = 11
EXPECTED_HOPS = 4
SOURCE_SHA = "e2a234488854fdeee267a2aa582aa082fce01d6e"


def analyze(
    validation: dict[str, Any],
    dpdk: dict[str, Any],
    reflector: dict[str, Any],
    native: dict[str, Any],
    kni_before: dict[str, int],
    kni_after: dict[str, int],
    kernel_path: dict[str, Any],
    kernel_filter: list[dict[str, Any]],
    manifest: dict[str, Any],
    route_before: str,
    route_after: str,
    dut_afxdp: str,
) -> dict[str, Any]:
    errors: list[str] = []
    expected = int(validation.get("expected_packets", 0))
    if expected <= 0 or not validation.get("passed"):
        errors.append("final sequence/path/hop validation failed")
    if validation.get("send_path_id") != RECIRC_PATH:
        errors.append("probe did not send the recirculation path ID")
    if validation.get("expected_path_id") != FINAL_PATH:
        errors.append("collector did not require the final path ID")
    if validation.get("expected_hop_count") != EXPECTED_HOPS:
        errors.append("collector did not require four logical NF hops")
    if int(validation.get("valid_packets", 0)) != expected:
        errors.append("not every offered packet reached final collection")
    for field in (
        "wrong_magic",
        "wrong_path_id",
        "wrong_hop_count",
        "duplicates",
        "out_of_order_packets",
        "missing_sequence_numbers",
        "malformed_packets",
    ):
        if int(validation.get(field, 0)) != 0:
            errors.append(f"final validation {field} is non-zero")

    for field in ("benchmark_packets", "nf1_packets", "nf2_packets",
                  "kni_enqueued"):
        if int(dpdk.get(field, -1)) != expected:
            errors.append(f"DPDK/KNI {field} is not exactly the offered count")
    for field in (
        "kni_enqueue_drops",
        "wrong_magic",
        "wrong_path_id",
        "wrong_hop_count",
        "hop_failures",
        "duplicates",
        "out_of_order_packets",
        "missing_sequence_numbers",
    ):
        if int(dpdk.get(field, -1)) != 0:
            errors.append(f"DPDK/KNI {field} is non-zero")

    if int(reflector.get("benchmark_rx", -1)) != 2 * expected:
        errors.append("reflector did not observe exactly recirculated plus final packets")
    if int(reflector.get("recirculation_transitions", -1)) != expected:
        errors.append("not every packet made exactly one recirculation transition")
    if int(reflector.get("final_packets", -1)) != expected:
        errors.append("reflector final-state count is incomplete")
    if int(reflector.get("invalid_state", -1)) != 0:
        errors.append("reflector observed an invalid path/hop state")

    if not native.get("passed"):
        errors.append("two-NF native manager audit failed")
    native_nfs = native.get("native_nfs", [])
    if len(native_nfs) != 2:
        errors.append("native manager did not expose exactly two NFs")
    for index, nf in enumerate(native_nfs):
        if int(nf.get("benchmark_packets", -1)) != expected:
            errors.append(f"native NF {index} benchmark count is not exact")
        if int(nf.get("benchmark_hop_failures", -1)) != 0:
            errors.append(f"native NF {index} hop failures are non-zero")
        if int(nf.get("drops", -1)) != 0:
            errors.append(f"native NF {index} drops are non-zero")

    counter_delta: dict[str, int] = {}
    for field in ("rx_packets", "rx_bytes", "rx_dropped"):
        try:
            counter_delta[field] = int(kni_after[field]) - int(kni_before[field])
        except (KeyError, TypeError, ValueError):
            errors.append(f"KNI kernel counter {field} is absent")
    if counter_delta.get("rx_packets", 0) < expected:
        errors.append("KNI kernel RX packet visibility is incomplete")
    frame_bytes = max(60, int(validation.get("frame_size", 64)) - 4)
    if counter_delta.get("rx_bytes", 0) < expected * frame_bytes:
        errors.append("KNI kernel RX byte visibility is incomplete")
    if counter_delta.get("rx_dropped", -1) != 0:
        errors.append("KNI kernel RX drops are non-zero")

    expected_kernel_path = {
        "interface": "amma_kni0",
        "egress": dut_afxdp,
        "mechanism": "tc-clsact-mirred",
        "ether_type": "0x88b5",
    }
    if kernel_path != expected_kernel_path:
        errors.append("owned KNI kernel redirect contract is incomplete")
    filter_actions = [
        action
        for entry in kernel_filter
        for action in entry.get("options", {}).get("actions", [])
        if entry.get("kind") == "flower" and action.get("kind") == "mirred"
    ]
    if len(filter_actions) != 1:
        errors.append("owned KNI kernel redirect action is not unique")
    else:
        action = filter_actions[0]
        action_stats = action.get("stats", {})
        if action.get("mirred_action") != "redirect":
            errors.append("KNI kernel action is not a redirect")
        if action.get("to_dev") != dut_afxdp:
            errors.append("KNI kernel redirect target is incorrect")
        if int(action_stats.get("packets", -1)) != expected:
            errors.append("KNI kernel redirect packet count is not exact")
        if int(action_stats.get("drops", -1)) != 0:
            errors.append("KNI kernel redirect drops are non-zero")
    if manifest.get("source_sha") != SOURCE_SHA:
        errors.append("KNI module source is not the pristine DPDK v20.05 pin")
    if manifest.get("compatibility_scope") != "kernel-api-only":
        errors.append("KNI module patch scope is not kernel-api-only")
    if route_before != route_after:
        errors.append("default route changed during the baseline")

    exact_transition = (
        expected > 0
        and int(reflector.get("recirculation_transitions", -1)) == expected
        and int(reflector.get("final_packets", -1)) == expected
        and int(reflector.get("benchmark_rx", -1)) == 2 * expected
        and int(reflector.get("invalid_state", -1)) == 0
    )
    return {
        "schema_version": 1,
        "passed": not errors,
        "errors": errors,
        "path": [
            "DUT Port 1 DPDK RX",
            "DPDK NF1",
            "DPDK NF2",
            "rte_kni",
            "Linux tc ingress redirect/kernel",
            "DUT Port 0 physical TX",
            "generator Port 0 XDP recirculation transition",
            "DUT Port 0 AF_XDP RX",
            "AF_XDP NF1",
            "AF_XDP NF2",
            "DUT Port 0 physical TX",
            "generator final collector",
        ],
        "expected_packets": expected,
        "recirculation_path_id": RECIRC_PATH,
        "final_path_id": FINAL_PATH,
        "expected_hop_count": EXPECTED_HOPS,
        "exactly_one_recirculation_transition": exact_transition,
        "kni_counter_delta": counter_delta,
        "validation": validation,
        "dpdk_kni": dpdk,
        "reflector": reflector,
        "native": native,
        "kernel_handoff": kernel_path,
        "kernel_filter": kernel_filter,
        "kni_manifest": manifest,
        "default_route_unchanged": route_before == route_after,
        "methodology": (
            "aggregate KNI handoff + Linux kernel path + physical NIC "
            "recirculation; not an isolated KNI-only cost"
        ),
    }


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validation", type=Path, required=True)
    parser.add_argument("--dpdk", type=Path, required=True)
    parser.add_argument("--reflector", type=Path, required=True)
    parser.add_argument("--native", type=Path, required=True)
    parser.add_argument("--kni-before", type=Path, required=True)
    parser.add_argument("--kni-after", type=Path, required=True)
    parser.add_argument("--kernel-path", type=Path, required=True)
    parser.add_argument("--kernel-filter", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--route-before", type=Path, required=True)
    parser.add_argument("--route-after", type=Path, required=True)
    parser.add_argument("--dut-afxdp", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    result = analyze(
        load(args.validation), load(args.dpdk), load(args.reflector),
        load(args.native), load(args.kni_before), load(args.kni_after),
        load(args.kernel_path), load(args.kernel_filter), load(args.manifest),
        args.route_before.read_text(encoding="utf-8"),
        args.route_after.read_text(encoding="utf-8"), args.dut_afxdp,
    )
    args.output.write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    if result["errors"]:
        for error in result["errors"]:
            print(f"KNI physical audit: {error}")
        return 1
    print(f"KNI physical recirculation audit PASS: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
