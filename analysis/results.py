#!/usr/bin/env python3
"""Validate scalar evidence and reproduce tables; optionally verify release sources."""

import argparse
import collections
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import statistics

ROOT = Path(__file__).resolve().parents[1]
VARIANTS = {
    "xdp_tx": (0, 8, 8),
    "dpdk_l2fwd": (0, 1, 8),
    "combined_manager_native_only": (2, 1, 8),
    "combined_manager_onvm_only": (2, 1, 8),
    "flash_vanilla": (1, 1, 8),
    "upstream_open_netvm": (2, 1, 8),
    "zero_copy_ipc_o2a": (4, 1, 9),
    "kni_physical_recirculation": (4, 1, 9),
}
SIZES = (64, 128, 512, 1024)
METRICS = (
    "offered_mpps", "rx_mpps", "rx_wire_gbps", "loss_pct",
    "latency_p50_us", "latency_p95_us", "latency_p99_us", "latency_p999_us",
    "active_core_equivalents", "dut_budget_utilization_pct", "cycles_per_packet",
    "cache_misses_per_packet", "context_switches_per_million_packets",
)
MANAGER_VARIANTS = {
    "combined_manager_native_only", "combined_manager_onvm_only",
    "zero_copy_ipc_o2a", "kni_physical_recirculation",
}


def require(condition, message):
    """Unlike assert, these evidence checks also run under python -O."""
    if not condition:
        raise ValueError(message)


def summarize(rows):
    groups = collections.defaultdict(list)
    for row in rows:
        variant = row["variant"]
        size = int(row["frame_size"])
        context = f"{variant}/{size}/repetition-{row['repetition']}"
        require(variant in VARIANTS, f"{context}: unknown variant")
        hops, queues, cores = VARIANTS[variant]
        expected = {
            "nf_hops": hops, "dut_queues": queues, "dut_cpu_budget": cores,
            "generator_queues": 10 if cores == 9 else 11,
            "traffic_flows": 56, "pause_control_frames": 0,
        }
        require(size in SIZES, f"{context}: unsupported size")
        for field, value in expected.items():
            require(int(row[field]) == value, f"{context}: invalid {field}")
        require(float(row["duration_seconds"]) == 30, f"{context}: duration")
        require(float(row["warmup_seconds"]) == 5, f"{context}: warmup")
        for field in (
            "correctness_pass", "generator_rate_pass", "cleanup_verified",
            "ethernet_pause_disabled",
        ):
            require(row[field] == "true", f"{context}: {field} failed")
        for field in ("ordering_preserved", "source_limit_observed"):
            require(row[field] in ("true", "false"), f"{context}: invalid {field}")
        out_of_order = int(row["out_of_order_packets"])
        require(out_of_order >= 0, f"{context}: negative reorder count")
        require(
            (row["ordering_preserved"] == "true") == (out_of_order == 0),
            f"{context}: ordering flag disagrees with count",
        )
        digest = row["source_point_sha256"]
        require(
            len(digest) == 64 and all(c in "0123456789abcdef" for c in digest),
            f"{context}: invalid point digest",
        )
        if variant in MANAGER_VARIANTS:
            require(
                row["implementation_commit"] == "be49d2e4dc75ae4f81c9fae53ecd123c04c1b728",
                f"{context}: unexpected measured implementation",
            )
        for field in METRICS:
            value = float(row[field])
            require(math.isfinite(value) and value >= 0, f"{context}: invalid {field}")
        offered = float(row["offered_mpps"])
        received = float(row["rx_mpps"])
        loss = float(row["loss_pct"])
        require(0 < received <= offered, f"{context}: invalid packet rates")
        require(
            abs(loss - (offered - received) / offered * 100) < 1e-7,
            f"{context}: loss disagrees with packet rates",
        )
        require(
            abs(received * (size + 20) * 8 / 1000 - float(row["rx_wire_gbps"])) < 1e-7,
            f"{context}: wire rate disagrees with packet rate",
        )
        requested = int(row["requested_offered_pps"])
        require(requested > 0, f"{context}: invalid requested rate")
        require(
            abs(offered * 1e6 / requested - 1) <= 0.01,
            f"{context}: generator outside 1% tolerance",
        )
        groups[variant, size].append(row)
    require(
        set(groups) == {(variant, size) for variant in VARIANTS for size in SIZES},
        "Expected all eight variants and four sizes",
    )
    output = []
    for (variant, size), runs in sorted(groups.items()):
        require(
            len(runs) == 3 and {int(r["repetition"]) for r in runs} == {1, 2, 3},
            f"{variant}/{size}: expected three independent repetitions",
        )
        require(
            len({r["requested_offered_pps"] for r in runs}) == 1,
            f"{variant}/{size}: repetitions must use a common requested rate",
        )
        hops, queues, cores = VARIANTS[variant]
        result = dict(
            variant=variant, frame_size=size, nf_hops=hops, dut_queues=queues,
            dut_cpu_budget=cores, generator_queues=runs[0]["generator_queues"],
            repetitions=3, requested_offered_pps=runs[0]["requested_offered_pps"],
            acquisition=runs[0]["acquisition"],
            source_limit_observed=any(r["source_limit_observed"] == "true" for r in runs),
            all_runs_ordered=all(r["ordering_preserved"] == "true" for r in runs),
            all_runs_zero_loss=all(float(r["loss_pct"]) == 0 for r in runs),
            out_of_order_packets_total=sum(int(r["out_of_order_packets"]) for r in runs),
        )
        for metric in METRICS:
            values = [float(r[metric]) for r in runs]
            result.update({
                metric + "_median": statistics.median(values),
                metric + "_minimum": min(values),
                metric + "_maximum": max(values),
            })
        output.append(result)
    # Validate all twelve repetition pairs, rather than four summary medians.
    paired = {
        (r["variant"], int(r["frame_size"]), int(r["repetition"])): r for r in rows
    }
    for size in SIZES:
        for repetition in (1, 2, 3):
            ipc = paired["zero_copy_ipc_o2a", size, repetition]
            kni = paired["kni_physical_recirculation", size, repetition]
            for field in (
                "requested_offered_pps", "dut_cpu_budget", "dut_queues",
                "generator_queues", "traffic_flows", "duration_seconds", "warmup_seconds",
            ):
                require(
                    ipc[field] == kni[field],
                    f"IPC/KNI {size} B repetition {repetition}: {field} differs",
                )
    return output


def encode(rows):
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--verify-release", action="store_true",
                        help="also check frozen release source hashes")
    args = parser.parse_args()
    path = ROOT / "results/final_results.csv"
    with (ROOT / "results/runs.csv").open() as stream:
        runs = list(csv.DictReader(stream))
    output = summarize(runs)
    text = encode(output)
    source = json.loads((ROOT / "results/provenance.json").read_text())
    require(
        hashlib.sha256((ROOT / "results/runs.csv").read_bytes()).hexdigest()
        == source["final_runs_sha256"],
        "Final per-run evidence changed",
    )
    for dataset in source["datasets"].values():
        if "release_verification_path" in dataset:
            artifact = ROOT / dataset["release_verification_path"]
            require(
                hashlib.sha256(artifact.read_bytes()).hexdigest()
                == dataset["verification_sha256"],
                f"Verification artifact changed: {artifact}",
            )
    if args.verify_release:
        for name, expected in source["manager_source_sha256"].items():
            require(
                hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == expected,
                f"Frozen release source changed: {name}",
            )
        print("Frozen release C/H source hashes match.")
    if args.check:
        require(path.read_text() == text, "Final table differs; regenerate analysis/results.py")
    else:
        path.write_text(text)
    print(f"Verified {len(runs)} final runs, {len(output)} cases, eight variants "
          "and 12 matched IPC/KNI pairs.")
    print("Full raw-identity audits are referenced in results/provenance.json.")


if __name__ == "__main__":
    main()
