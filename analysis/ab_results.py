#!/usr/bin/env python3
"""Reproduce the separate historical 24-run ONVM copy-removal A/B."""

import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import statistics

ROOT = Path(__file__).resolve().parents[1]
METRICS = ("rx_mpps", "cycles_per_packet", "cache_misses_per_packet", "loss_pct")


def summarize(directory):
    manifest = json.loads((directory / "manifest.json").read_text())
    groups = {}
    seen = set()
    for name, provenance in manifest["points"].items():
        path = directory / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != provenance["sha256"]:
            raise ValueError(f"A/B evidence digest differs: {name}")
        row = json.loads(path.read_text())
        build, size, rep = path.stem.split("-")
        size, rep = int(size), int(rep.removeprefix("r"))
        identity = build, size, rep
        if (build not in ("base", "zc") or size not in (64, 128, 512, 1024)
                or rep not in (1, 2, 3) or identity in seen):
            raise ValueError(f"Invalid/duplicate A/B identity: {name}")
        seen.add(identity)
        if (row["frame_size"] != size or row["repetition"] != rep
                or row["variant"] != "combined_manager_onvm_only"
                or row["duration_seconds"] != 30 or row["nf_count"] != 2
                or row["dut_queues"] != 1 or row["generator_queues"] != 11
                or row["traffic_flows"] != 56):
            raise ValueError(f"Invalid A/B workload: {name}")
        for field in ("correctness_pass", "generator_rate_pass", "cleanup_verified",
                      "ethernet_pause_disabled"):
            if row[field] is not True:
                raise ValueError(f"A/B {field} failed: {name}")
        for field in METRICS:
            if not math.isfinite(row[field]) or row[field] < 0:
                raise ValueError(f"Invalid A/B {field}: {name}")
        if row["received_packets"] > row["offered_packets"] or row["pause_control_frames"]:
            raise ValueError(f"Invalid A/B accounting: {name}")
        groups.setdefault((build, size), []).append(row)
    expected = {(b, s, r) for b in ("base", "zc") for s in (64, 128, 512, 1024)
                for r in (1, 2, 3)}
    if seen != expected:
        raise ValueError("A/B requires all 24 independent points")
    output = []
    for size in (64, 128, 512, 1024):
        summary = {"frame_size": size}
        for build in ("base", "zc"):
            for metric in METRICS:
                summary[f"{build}_{metric}"] = statistics.median(
                    row[metric] for row in groups[build, size])
        summary["gain_pct"] = (summary["zc_rx_mpps"] / summary["base_rx_mpps"] - 1) * 100
        output.append(summary)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    rows = summarize(ROOT / "results/ab")
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    path = ROOT / "results/ab_results.csv"
    if args.check:
        if path.read_text() != stream.getvalue():
            raise ValueError("A/B table differs from evidence; regenerate analysis/ab_results.py")
    else:
        path.write_text(stream.getvalue())
    print("Verified 24 historical A/B points and four size summaries.")


if __name__ == "__main__":
    main()
