#!/usr/bin/env python3
"""Summarize the policy-matched adapter comparison from validated raw points."""
import argparse
from collections import defaultdict
import csv
import hashlib
import json
from pathlib import Path
from statistics import median

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--session", type=Path, action="append", required=True)
parser.add_argument("--output", type=Path, required=True)
args = parser.parse_args()
args.output.mkdir(parents=True, exist_ok=True)

def read(path):
    return json.loads(path.read_text())

def med(records, name):
    return median(r[name] for r in records if r.get(name) is not None) if any(
        r.get(name) is not None for r in records) else None

rows = []
paired = []
replicates = defaultdict(dict)
for session in args.session:
    state = read(session / "campaign-status.json")
    by_path = {r["relative"]: r for r in state["points"]}
    def validated(paths):
        values = []
        for key in paths:
            record = by_path[key]
            evidence = session / key / record["evidence_file"]
            if hashlib.sha256(evidence.read_bytes()).hexdigest() != record["evidence_sha256"]:
                raise ValueError(f"Evidence hash differs in {evidence}")
            if record["classification"] != "valid" or record["returncode"] != 0:
                continue
            point = read(evidence)
            if not all(point.get(k) for k in ("correctness_pass", "cleanup_verified", "generator_rate_pass")):
                raise ValueError(f"Audit failed in {evidence}")
            values.append(point)
        return values
    for key, case in sorted(state["cases"].items()):
        pdr = validated(case["pdr"]["records"])
        if len(pdr) != 5 or any(r["loss_pct"] > .1 for r in pdr):
            raise ValueError(f"Missing or failed PDR confirms in {key}")
        common = validated(case["common_load_records"])
        received = [row["rx_mpps"] for row in pdr]
        for phase, paths in (("confirmation", case["pdr"]["records"]),
                             ("common", case["common_load_records"])):
            group = replicates[session.name, case["frame_size"], phase]
            points = []
            for path in paths:
                value = validated([path])
                if value:
                    repeat = int(Path(path).name.rsplit("-r", 1)[1])
                    points.append((repeat, value[0]))
            group[case["plan"]["kind"]] = dict(points)
        rows.append(dict(session=session.name, frame_bytes=case["frame_size"],
                         system=case["plan"]["kind"], valid_confirms=len(pdr),
                         pdr_median_mpps=median(received), pdr_min_mpps=min(received),
                         pdr_max_mpps=max(received), pdr_max_loss_pct=max(r["loss_pct"] for r in pdr),
                         common_valid=len(common), common_target_pps=case["common_load_pps"],
                         common_offered_mpps=med(common, "offered_mpps"),
                         common_delivered_mpps=med(common, "rx_mpps"), common_loss_pct=med(common, "loss_pct"),
                         common_median_p50_us=med(common, "latency_p50_us"),
                         common_median_p99_us=med(common, "latency_p99_us"),
                         common_median_cycles=med(common, "cycles_per_packet"),
                         common_median_cache_misses=med(common, "cache_misses_per_packet"),
                         common_median_occupied_cores=med(common, "active_core_equivalents"),
                         pdr_run_ids=";".join(case["pdr"]["records"]),
                         common_run_ids=";".join(case["common_load_records"])))

def write_csv(name, records):
    if not records:
        return
    with (args.output / name).open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows({k: "NA" if v is None else v for k, v in row.items()} for row in records)

write_csv("comparison.csv", rows)
for (session, size, phase), group in sorted(replicates.items()):
    for reference in ("xpm-classifier", "adapter-dedicated", "adapter-fused"):
        redirect, baseline = group.get("xpm-redirect", {}), group.get(reference, {})
        for repeat in sorted(redirect.keys() & baseline.keys()):
            current, other = redirect[repeat], baseline[repeat]
            if phase == "common" and abs(current["offered_mpps"] / other["offered_mpps"] - 1) > .005:
                continue
            metrics = ("rx_mpps",) if phase == "confirmation" else (
                "offered_mpps", "rx_mpps", "loss_pct", "latency_p50_us", "latency_p99_us",
                "cycles_per_packet", "cache_misses_per_packet", "active_core_equivalents")
            for metric in metrics:
                a, b = current.get(metric), other.get(metric)
                paired.append(dict(session=session, frame_bytes=size, phase=phase, repeat=repeat,
                    contrast=f"xpm-redirect vs {reference}", metric=metric, xpm_redirect=a, reference=b,
                    difference=None if a is None or b is None else a-b,
                    difference_pct=None if a is None or not b else 100*(a/b-1)))
write_csv("paired-observations.csv", paired)
distributions = defaultdict(list)
for row in paired:
    key = tuple(row[k] for k in ("session", "frame_bytes", "phase", "contrast", "metric"))
    distributions[key].append(row)
spread = []
for key, values in sorted(distributions.items()):
    rows_with_pair = [v["difference"] for v in values if v["difference"] is not None]
    percentages = [v["difference_pct"] for v in values if v["difference_pct"] is not None]
    spread.append(dict(zip(("session", "frame_bytes", "phase", "contrast", "metric"), key),
        pairs=len(rows_with_pair), median_difference=median(rows_with_pair) if rows_with_pair else None,
        min_difference=min(rows_with_pair, default=None), max_difference=max(rows_with_pair, default=None),
        median_difference_pct=median(percentages) if percentages else None))
write_csv("paired-summary.csv", spread)
groups = defaultdict(dict)
for row in rows:
    groups[(row["session"], row["frame_bytes"])][row["system"]] = row["pdr_median_mpps"]
report = ["# E2 policy-matched adapter comparison", "",
          "| Session | Frame (B) | XPM redirect | XPM classifier | Dedicated adapter | Fused adapter | Redirect XPM vs faster adapter (%) |",
          "|---|---:|---:|---:|---:|---:|---:|"]
for (session, size), group in sorted(groups.items()):
    values = [group[k] for k in ("xpm-redirect", "xpm-classifier", "adapter-dedicated", "adapter-fused")]
    gain = (values[0] / max(values[2:]) - 1) * 100
    report.append(f"| {session} | {size} | {values[0]:.3f} | {values[1]:.3f} | {values[2]:.3f} | {values[3]:.3f} | {gain:+.2f} |")
report += ["", "Rates are median delivered Mpps at the 0.1% loss threshold. The release adapter uses the PMD's default XSK program. Its launcher has no equivalent classifier setting. The classifier experiment changes the XDP program inside XPM while preserving the manager and NF binaries. The common-load table includes measured offered and delivered rates and loss.",
           "", "The paired spread at the confirmed operating points measures delivered-rate variation over five repetitions at preset rates. It does not estimate variation in the PDR search or independent sessions. Common-load comparisons are paired by randomized block and require actual offered rates to agree within 0.5%."]
(args.output / "report.md").write_text("\n".join(report) + "\n")
