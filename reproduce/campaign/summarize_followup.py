#!/usr/bin/env python3
"""Summarize audited E3/E4/C1/E5/E6 run records, retaining invalid attempts."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys
from statistics import median

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paths import recorded_path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--session", type=Path, required=True)
parser.add_argument("--output", type=Path, required=True)
args = parser.parse_args()
args.output.mkdir(parents=True, exist_ok=True)

def read(path):
    return json.loads(path.read_text())

def write_csv(name, rows):
    if not rows:
        return
    with (args.output / name).open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows({key: "NA" if value is None else value for key, value in row.items()} for row in rows)

def fmt(number):
    return f"{number:.6g}" if number is not None else "NA"

def stats(values):
    return (median(values), min(values), max(values)) if values else (None, None, None)

def frozen_result(record):
    if record["status"] != "valid":
        return None
    raw = recorded_path(record["path"]) / record["evidence_file"]
    if hashlib.sha256(raw.read_bytes()).hexdigest() != record["evidence_sha256"]:
        raise ValueError(f"Changed run evidence {raw}")
    result = read(raw)
    if not all(result.get(key) for key in ("correctness_pass", "generator_rate_pass", "cleanup_verified")):
        raise ValueError(f"Invalid point in aggregate {raw}")
    return result

source = read(args.session / "runs.json")
rows = []
for r in source:
    result = frozen_result(r)
    chains = (result or {}).get("chains", {"": result or {}})
    for name, details in chains.items():
        rows.append(dict(label=r["label"], frame_bytes=r["size"], rate_pps=r["rate"],
            repeat=r["repeat"], duration_s=r["duration"], status=r["status"], chain=name or None,
            offered_pps=(None if details.get("offered_mpps") is None else details["offered_mpps"] * 1e6),
            delivered_mpps=details.get("rx_mpps"), loss_pct=details.get("loss_pct"),
            rtt_p99_us=details.get("latency_p99_us"), cycles_per_packet=details.get("cycles_per_packet"),
            cache_misses_per_packet=details.get("cache_misses_per_packet"),
            instrumentation_env=json.dumps(r.get("env"), sort_keys=True),
            evidence_sha256=r.get("evidence_sha256"), path=r["path"]))
write_csv("audited-points.csv", rows)

groups = {}
for row in rows:
    key = (row["label"], row["frame_bytes"], row["rate_pps"], row["chain"])
    groups.setdefault(key, []).append(row)
summary = []
for key, attempts in groups.items():
    good = [entry for entry in attempts if entry["status"] == "valid"]
    for field in ("offered_pps", "delivered_mpps", "loss_pct", "rtt_p99_us",
                  "cycles_per_packet", "cache_misses_per_packet"):
        values = [entry[field] for entry in good if entry[field] is not None]
        med, low, high = stats(values)
        summary.append(dict(label=key[0], frame_bytes=key[1], requested_pps=key[2], chain=key[3],
            attempted=len(attempts), valid=len(good), metric=field, median=med, minimum=low, maximum=high))
write_csv("summary.csv", summary)

meta = read(args.session / "manifest.json")["settings"]
report = [f"# {meta['task']} live results", "",
          f"Valid point attempts {sum(r['status']=='valid' for r in source)}/{len(source)}.", ""]
if meta["task"] == "E4":
    anchors = {name: args.session / f"split-solo-{name}-pdr.json" for name in ("native", "onvm")}
    for name, path in anchors.items():
        if path.exists():
            value = read(path)
            report.append(f"- Fresh {name} solo PDR {value['delivered_mpps']:.3f} Mpps delivered.")
    report += ["", "| Native / ONVM target | Solo loss medians (%) | Concurrent loss medians (%) | Concurrent total (Mpps) | Both ≤0.1% in all repeats |",
               "|---|---:|---:|---:|---|"]
    comparisons = []
    for native_fraction, onvm_fraction in [(f, f) for f in (25, 50, 75, 90)] + [(90, 25), (25, 90)]:
        table = {}
        concurrent = (f"both-{native_fraction}pct" if native_fraction == onvm_fraction else
                      f"both-native{native_fraction}-onvm{onvm_fraction}pct")
        for active, label in (("native", f"native-{native_fraction}pct"),
                              ("onvm", f"onvm-{onvm_fraction}pct"), ("both", concurrent)):
            subset = [r for r in rows if r["label"] == label and r["status"] == "valid"]
            for r in subset:
                table[active, r["chain"], r["repeat"]] = r
        simultaneous = [r for (active, _, _), r in table.items() if active == "both"]
        ok = len(simultaneous) == 6 and all(r["loss_pct"] <= .1 for r in simultaneous)
        totals = [table["both","native",rep]["delivered_mpps"] + table["both","onvm",rep]["delivered_mpps"]
                  for rep in (1, 2, 3) if ("both","native",rep) in table and ("both","onvm",rep) in table]
        cells = [fmt(stats([r["loss_pct"] for (a,c,_), r in table.items() if (a,c) == key])[0])
                 for key in (("native","native"), ("onvm","onvm"), ("both","native"), ("both","onvm"))]
        report.append(f"| {native_fraction}% / {onvm_fraction}% | {cells[0]} / {cells[1]} | "
                      f"{cells[2]} / {cells[3]} | {fmt(stats(totals)[0])} | {'yes' if ok else 'not established'} |")
        for chain in ("native", "onvm"):
            for rep in (1, 2, 3):
                solo, both = table.get((chain,chain,rep)), table.get(("both",chain,rep))
                if solo and both and abs(both["offered_pps"]/solo["offered_pps"] - 1) <= .005:
                    comparisons.append(dict(native_fraction_pct=native_fraction, onvm_fraction_pct=onvm_fraction,
                        chain=chain, block=rep,
                        added_loss_pp=both["loss_pct"]-solo["loss_pct"],
                        delivery_retention=both["delivered_mpps"]/solo["delivered_mpps"] if solo["delivered_mpps"] else None,
                        added_p99_us=both["rtt_p99_us"]-solo["rtt_p99_us"]
                        if both["rtt_p99_us"] is not None and solo["rtt_p99_us"] is not None else None))
    write_csv("paired-interference.csv", comparisons)
elif meta["task"] == "E3":
    from audit_e3 import summarize
    summarize(source, args.output)
    report += ["| Diagnostic | Bytes | Offered pps | Valid repeats | Median loss (%) [min, max] |",
               "|---|---:|---:|---:|---:|"]
    for r in summary:
        if r["metric"] == "loss_pct" and r["label"].startswith(("confirm-", "pacing-", "release-", "instrumented-")):
            report.append(f"| {r['label']} | {r['frame_bytes']} | {r['requested_pps']} | {r['valid']} | "
                          f"{fmt(r['median'])} [{fmt(r['minimum'])}, {fmt(r['maximum'])}] |")
    report += ["", "Samples show available software buffers and channel servicing at sampled times. "
               "The sender histogram records accepted DPDK enqueue batches and sampled per-queue enqueue gaps, a software proxy for transmitted bursts. The receiver-series cadence cannot recover wire interarrival times."]
elif meta["task"] == "C1":
    series = args.session / "recovery-series.json"
    recovery = read(series) if series.exists() else []
    good = sum(r["recovery_verified"] for r in recovery)
    trials = []
    for attempt in recovery:
        raw = recorded_path(attempt["path"])
        record = read(raw / "recovery-audit.json")
        packet = read(raw / "measurement-summary.json")
        timeline = record["timeline"]
        counts = record["frame_accounting"]
        reclaim = record["reclaim"] or {}
        trials.append(dict(variant=attempt["variant"], signal=attempt["signal"], verified=record["verified"],
            offered_mpps=packet["offered_mpps"], unintended_loss_pct=packet["loss_pct"],
            gap_ms=timeline.get("gap_ms"), restart_to_ready_ms=timeline.get("restart_to_ready_ms"),
            reclaim_ms=timeline.get("reclaim_ms"), signal_to_first_packet_ms=timeline.get("kill_to_first_packet_ms"),
            receiver_recovered=timeline.get("recovered"), reclaimed_frames=reclaim.get("frames_reclaimed"),
            swept_frames=reclaim.get("swept_frames"), untagged_frames=reclaim.get("untagged_frames"),
            sweep_refused=reclaim.get("sweep_refused"), outstanding_frames=counts.get("tx_inflight"),
            unaccounted_frames=counts.get("unaccounted"), overcounted_frames=counts.get("overcounted"), path=str(raw)))
    write_csv("recovery-trials.csv", trials)
    report += [f"{good}/{len(recovery)} recorded signal trials met the live restart and frame accounting gate.",
               "The release tests exercise normal NF process termination. The publication-window fixture remains separate.",
               "", "| Cohort | Trials | Verified | Median receiver gap (ms) [min, max] |",
               "|---|---:|---:|---:|"]
    for cohort in sorted({r["variant"] for r in trials}):
        members = [r for r in trials if r["variant"] == cohort]
        gaps = [r["gap_ms"] for r in members if r["verified"] and r["gap_ms"] is not None]
        med, lo, hi = stats(gaps)
        report.append(f"| {cohort} | {len(members)} | {sum(r['verified'] for r in members)} | "
                      f"{fmt(med)} [{fmt(lo)}, {fmt(hi)}] |")
elif meta["task"] in ("E5", "E6"):
    if meta["task"] == "E5":
        from audit_e3 import summarize
        summarize([r for r in source if r["label"].startswith("residence-")], args.output)
    indexed = {(r["label"], r["frame_bytes"], r["repeat"]): r for r in rows if r["status"] == "valid"}
    prefix = "common" if meta["task"] == "E5" else "real-nfs"
    pairs = []
    for (label, size, repeat), transfer in indexed.items():
        if label != f"{prefix}-transfer":
            continue
        copy = indexed.get((f"{prefix}-copy", size, repeat))
        if copy is None or abs(transfer["offered_pps"]/copy["offered_pps"]-1) > .005:
            continue
        pair = dict(frame_bytes=size, repeat=repeat, offered_pps=transfer["offered_pps"],
                    transfer_run=transfer["path"], copy_run=copy["path"])
        for name in ("delivered_mpps", "loss_pct", "rtt_p99_us", "cycles_per_packet", "cache_misses_per_packet"):
            a, b = transfer[name], copy[name]
            pair[f"transfer_{name}"] = a
            pair[f"copy_{name}"] = b
            pair[f"transfer_minus_copy_{name}"] = a-b if a is not None and b is not None else None
            pair[f"relative_transfer_difference_{name}_pct"] = 100*(a/b-1) if a is not None and b else None
        pairs.append(pair)
    write_csv("paired-common-load.csv", pairs)
    if pairs:
        report += ["| Bytes | Matched pairs | Transfer − copy loss (percentage points) | Transfer − copy p99 RTT (µs) | Transfer − copy cache misses / delivered packet |",
                   "|---|---:|---:|---:|---:|"]
        for size in sorted({r["frame_bytes"] for r in pairs}):
            matching = [row for row in pairs if row["frame_bytes"] == size]
            changes = [fmt(stats([r[key] for r in matching if r[key] is not None])[0]) for key in
                       ("transfer_minus_copy_loss_pct", "transfer_minus_copy_rtt_p99_us",
                        "transfer_minus_copy_cache_misses_per_packet")]
            report.append(f"| {size} | {len(matching)} | " + " | ".join(changes) + " |")
        report.append("")
    report += ["See summary.csv for the distributions and audited-points.csv for the raw evidence index.",
               "Interpret the cache and cycle differences at the common delivered load and treat failed confirmations separately."]
(args.output / "report.md").write_text("\n".join(report) + "\n")
