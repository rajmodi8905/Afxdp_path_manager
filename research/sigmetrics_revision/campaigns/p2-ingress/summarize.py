#!/usr/bin/env python3
"""Turn a P2 campaign directory into one CSV row per point (and one JSON per
point next to it): offered/delivered/loss and cycles per packet from the
audited point record, plus the ingress loss-interval classification of
bench/analysis/ingress_rootcause.py.

  summarize.py <campaign output> --config bench/config/amma.env > p2-points.csv

Points without the NIC or manager series (e.g. default-build overhead points)
get the measurement columns only; analysis errors are reported per row,
never silently dropped.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "bench/analysis"))
sys.path.insert(0, str(ROOT / "bench/common"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ingress_rootcause as rc  # noqa: E402
from sweep import INGRESS  # noqa: E402

FIELDS = ["directory", "block", "variant", "frame_size", "offered_pps", "repetition", "build",
          "status", "offered_mpps", "rx_mpps", "loss_pct", "cycles_per_packet", "errors",
          "rx_out_of_buffer_total", "loss_intervals", "analysis_error"]
FIELDS += [f"{name}_drops" for name in rc.CLASSES]
FIELDS += ["flag_burst_drops", "flag_rx_backlog_drops", "flag_refill_lag_drops",
           "flag_delayed_return_drops", "residence_p50_high_ns", "residence_p99_high_ns",
           "residence_observed_fraction", "littles_mean_residence_ns",
           "loss_free_min_median", "loss_fill_occ_min_median"]


def parse_env(path: Path) -> dict:
    values = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip('"')
    return values


def summarize_point(directory: Path, base: Path, config: dict, limits: dict) -> dict:
    meta = json.loads((directory / "raw/p2-point.json").read_text())
    row = {k: meta.get(k) for k in ("block", "variant", "frame_size", "offered_pps",
                                    "repetition", "build", "status")}
    row["directory"] = str(directory.relative_to(base))
    record = directory / "point.json"
    if not record.exists():
        record = directory / "measurement-summary.json"
    if record.exists():
        point = json.loads(record.read_text())
        for key in ("offered_mpps", "rx_mpps", "loss_pct", "cycles_per_packet"):
            row[key] = point.get(key)
        row["errors"] = ";".join(point.get("errors", []))
    role, socket = INGRESS[meta["variant"]]
    try:
        result = rc.analyze(directory / "raw", config[role], socket, limits)
    except (FileNotFoundError, ValueError, KeyError) as error:
        row["analysis_error"] = str(error)
        return row
    (directory / "raw/ingress-rootcause.json").write_text(json.dumps(result, indent=1) + "\n")
    row["rx_out_of_buffer_total"] = result["rx_out_of_buffer_total"]
    row["loss_intervals"] = result["loss_intervals"]
    for name in rc.CLASSES:
        row[f"{name}_drops"] = result["class_totals"][name]["drops"]
    for flag in ("burst", "rx_backlog", "refill_lag", "delayed_return"):
        row[f"flag_{flag}_drops"] = result["flag_totals"].get(flag, {}).get("drops", 0)
    residence = result.get("residence", {})
    percentiles = residence.get("percentiles", {})
    row["residence_p50_high_ns"] = percentiles.get("p50", {}).get("high_ns")
    row["residence_p99_high_ns"] = percentiles.get("p99", {}).get("high_ns")
    row["residence_observed_fraction"] = residence.get("observed_fraction")
    row["littles_mean_residence_ns"] = result.get("littles_law", {}).get("mean_residence_ns")
    row["loss_free_min_median"] = result["loss_vs_no_loss"]["free_min"]["loss_median"]
    row["loss_fill_occ_min_median"] = result["loss_vs_no_loss"]["fill_occ_min"]["loss_median"]
    return row


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("campaign", type=Path)
    parser.add_argument("--config", type=Path, default=ROOT / "bench/config/amma.env")
    args = parser.parse_args(argv)
    config = parse_env(args.config)
    writer = csv.DictWriter(sys.stdout, fieldnames=FIELDS, extrasaction="ignore")
    writer.writeheader()
    for marker in sorted(args.campaign.glob("points/**/raw/p2-point.json")):
        writer.writerow(summarize_point(marker.parent.parent, args.campaign, config,
                                        dict(rc.DEFAULTS)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
