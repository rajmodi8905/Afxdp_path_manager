#!/usr/bin/env python3
"""Reuse the matched pre-/post-deferred-drop forwarding controls."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paths import recorded_path


def load(path):
    return json.loads(path.read_text())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    archive = args.archive.resolve()
    manifest = load(archive / "acquisition-manifest.json")
    for path, expected in manifest["sha256"].items():
        candidate = recorded_path(path)
        if candidate.is_file() and hashlib.sha256(candidate.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Input hash differs at {candidate}")
    observations = {}
    for size, rep, treatment in manifest["points"]:
        record = archive / f"{size}-{treatment}-r{rep}/point.json"
        point = load(record)
        if point["variant"] != "combined_manager_onvm_only" or not all(point[k] for k in
                ("generator_rate_pass", "correctness_pass", "cleanup_verified")):
            raise ValueError(f"Control failed its original gates: {record}")
        observations[size, rep, treatment] = (record, point)
    rows = []
    for size, rep in sorted({(size, rep) for size, rep, _ in observations}):
        old_path, baseline = observations[size, rep, "before"]
        new_path, repaired = observations[size, rep, "after"]
        if abs(repaired["offered_mpps"]/baseline["offered_mpps"]-1) > .005:
            raise ValueError("Offered rate differs within the forwarding control")
        row = dict(frame_bytes=size, repeat=rep, baseline=str(old_path), repaired=str(new_path))
        for metric in ("offered_mpps", "rx_mpps", "loss_pct", "latency_p99_us", "cycles_per_packet"):
            a, b = repaired[metric], baseline[metric]
            row[f"before_{metric}"] = b
            row[f"after_{metric}"] = a
            row[f"after_minus_before_{metric}"] = a-b
        rows.append(row)
    with args.output.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
