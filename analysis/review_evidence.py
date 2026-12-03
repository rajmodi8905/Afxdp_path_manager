#!/usr/bin/env python3
"""Check the review's immutable hardware qualification and route-gate records."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ERROR_FIELDS = (
    "invalid_frame_returns", "duplicate_frame_returns", "wrong_slice_returns",
    "illegal_frame_transitions", "unsupported_mbuf", "copy_rx_packets", "copy_tx_packets",
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_verified(directory, name, digest):
    path = directory / name
    require(hashlib.sha256(path.read_bytes()).hexdigest() == digest,
            f"Hardware evidence digest differs: {name}")
    return json.loads(path.read_text())


def verify(directory):
    manifest = json.loads((directory / "gates.json").read_text())
    expected = {(build, mode) for build in ("release", "validation")
                for mode in ("off", "a2o", "o2a", "bidir")}
    seen = set()
    for entry in manifest["gates"]:
        key = entry["build"], entry["mode"]
        require(key not in seen, "Duplicate route gate")
        seen.add(key)
        gate = read_verified(directory, entry["file"], entry["sha256"])
        require((gate["build"], gate["mode"]) == key and gate["gate_pass"] is True,
                f"Invalid route gate: {key}")
        audit = gate["frame_audit"]
        require(audit["frames"] == 65536 and audit["unaccounted"] == 0
                and audit["overcounted"] == 0, f"Frame audit failed: {key}")
        require(sum(audit[field] for field in ("free", "kernel_fill", "tx_inflight"))
                == audit["frames"], f"Frame conservation failed: {key}")
        for port in ("port0", "port1"):
            stats = gate["final_stats"][port]
            require(stats["zero_copy"] is True, f"Socket not zero copy: {key}/{port}")
            require(stats["rx_packets"] > 0, f"No ingress traffic: {key}/{port}")
            egress = {"off": ("port0", "port1"), "a2o": ("port1",),
                      "o2a": ("port0",), "bidir": ("port0", "port1")}
            if port in egress[entry["mode"]]:
                require(stats["tx_packets"] > 0, f"No egress traffic: {key}/{port}")
            require(all(stats[field] == 0 for field in ERROR_FIELDS),
                    f"Ownership/copy counters failed: {key}/{port}")
        if entry["mode"] != "off":
            cross = gate["final_stats"]["crosschain"]
            require(cross["handoff_packets"] > 0
                    and cross["handoff_zero_copy_packets"] == cross["handoff_packets"]
                    and cross["handoff_copy_packets"] == 0
                    and cross["unsupported_mbuf"] == 0, f"IPC audit failed: {key}")
    require(seen == expected, "Expected eight release/validation route gates")

    qualification = json.loads((directory / "qualification.json").read_text())
    expected = {(variant, size) for variant in (
        "combined_manager_native_only", "combined_manager_onvm_only", "zero_copy_ipc_o2a"
    ) for size in (64, 1024)}
    seen = set()
    for entry in qualification["runs"]:
        point = read_verified(directory, entry["tracked_point"], entry["point_sha256"])
        key = point["variant"], point["frame_size"]
        require(key not in seen and key == (entry["variant"], entry["frame_size"]),
                "Duplicate/mismatched qualification")
        seen.add(key)
        hops = 4 if point["variant"] == "zero_copy_ipc_o2a" else 2
        require(point["nf_count"] == hops and point["duration_seconds"] == 30,
                f"Qualification workload differs: {key}")
        require(all(point[field] is True for field in (
            "correctness_pass", "generator_rate_pass", "cleanup_verified", "ordering_preserved"
        )), f"Qualification checks failed: {key}")
        require(point["offered_packets"] == point["received_packets"] > 0
                and point["loss_pct"] == 0 and point["out_of_order_packets"] == 0,
                f"Qualification packet accounting failed: {key}")
    require(seen == expected, "Expected six low-load qualification points")
    print("Verified eight route gates and six low-load correctness points; no NDR claim.")


if __name__ == "__main__":
    verify(ROOT / "results/hardware-review")
