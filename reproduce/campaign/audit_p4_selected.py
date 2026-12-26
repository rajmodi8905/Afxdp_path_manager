#!/usr/bin/env python3
"""Verify the two P4 sessions used in the selected manuscript comparison."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
from statistics import median


def confirmed_rates(base, profiles):
    state = json.loads((base / "campaign-status.json").read_text())
    points = {row["relative"]: row for row in state["points"]}
    rates = {}
    for key, case in state["cases"].items():
        profile, size = key.rsplit("/", 1)
        if profile not in profiles:
            continue
        paths = case["pdr"]["records"]
        if len(paths) != 5 or len(set(paths)) != 5:
            raise ValueError(f"{base.name}: expected five independent confirmation records for {key}")
        received = []
        for rel in paths:
            record = points[rel]
            file = base / rel / record["evidence_file"]
            raw = file.read_bytes()
            if hashlib.sha256(raw).hexdigest() != record["evidence_sha256"]:
                raise ValueError(f"Changed evidence in {file}")
            point = json.loads(raw)
            if not (record["classification"] == "valid" and point["frame_size"] == int(size)
                    and all(point[k] for k in ("correctness_pass", "generator_rate_pass", "cleanup_verified"))
                    and point["loss_pct"] <= .1 and abs(point["duration_seconds"] - 30) <= .05):
                raise ValueError(f"Unqualified PDR point in {file}")
            received.append(point["rx_mpps"])
        rates[profile, int(size)] = dict(median=median(received), low=min(received), high=max(received), runs=paths)
    return rates


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--redirect", type=Path, required=True)
    parser.add_argument("--adapters", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    profiles = ("xpm-o2a", "adapter-dedicated", "adapter-fused")
    rates = confirmed_rates(args.redirect, profiles[:1]) | confirmed_rates(args.adapters, profiles[1:])
    rows = []
    for size in (64, 128, 1024, 1518):
        xpm, dedicated, fused = (rates[name, size] for name in profiles)
        row = dict(frame_bytes=size, relative_to_fastest_adapter_pct=100*(
                   xpm["median"]/max(dedicated["median"], fused["median"])-1))
        for prefix, rate in (("xpm_redirect", xpm), ("dedicated", dedicated), ("fused", fused)):
            row.update({f"{prefix}_median_mpps": rate["median"], f"{prefix}_min_mpps": rate["low"],
                        f"{prefix}_max_mpps": rate["high"], f"{prefix}_point_ids": ";".join(rate["runs"])})
        rows.append(row)
    with args.output.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
