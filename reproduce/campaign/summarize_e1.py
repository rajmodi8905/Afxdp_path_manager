#!/usr/bin/env python3
"""Generate E1 tables and paired contrasts from recorded hardware sessions."""
import argparse
import csv
import json
import math
from pathlib import Path
import re
from statistics import median

CONDITIONS = {
    "A": "Linux TCP on Q0",
    "B": "Linux TCP on Q1",
    "C": "Bound XPM, zero offered XPM packets, TCP on Q0",
    "D": "Bound XPM, zero offered XPM packets, TCP on Q1",
    "E": "Loaded XPM, TCP on Q0",
    "F": "Loaded XPM, TCP on Q1",
    "G": "Loaded XPM, no TCP",
}
METRICS = ("tcp_receiver_mbps", "tcp_sender_retransmits", "xpm_offered_mpps",
           "xpm_delivered_mpps", "xpm_loss_pct", "xpm_p99_us", "rx0_packets",
           "rx1_packets", "rx0_xsk_packets", "rx1_xsk_packets", "rx0_xdp_drop",
           "rx1_xdp_drop", "rx0_xsk_xdp_drop", "rx1_xsk_xdp_drop", "rx_out_of_buffer")

def read(path):
    return json.loads(path.read_text())

def verify_raw(row, path):
    measured = path / ("e1-observation" if row["condition"] in "EFG" else "raw")
    first, last = [read(measured / f"measurement-{tag}.json") for tag in ("before", "after")]
    for name, expected in row["counters"].items():
        if expected is not None and last["queues"][name] - first["queues"][name] != expected:
            raise ValueError(f"Counter value differs from raw evidence in {path}: {name}")
    generator = read(path / "generator/result.json")
    if row["condition"] in "EFG":
        duration = generator["duration_seconds"]
        for name, field in (("xpm_offered_mpps", "offered_packets"), ("xpm_delivered_mpps", "received_packets")):
            if not math.isclose(row[name], generator[field] / duration / 1e6, rel_tol=1e-8):
                raise ValueError(f"Measured XPM rate differs from generator evidence in {path}: {name}")
    elif generator["offered_packets"] or generator["warmup_offered_packets"]:
        raise ValueError(f"An idle condition sent benchmark traffic in {path}")
    if row["condition"] != "G":
        start, end = row["tcp_samples"]
        tcp = row["tcp"]
        peer = tcp["peer"]
        payload = end["bytes_received"][peer] - start["bytes_received"][peer]
        seconds = end["wall"] - start["wall"]
        if not math.isclose(payload * 8 / seconds / 1e6, tcp["receiver_mbps"], rel_tol=1e-12):
            raise ValueError(f"TCP receiver rate differs from socket evidence in {path}")

def cpu_observations(row, path):
    if not row["valid"]:
        return {}
    measured = path / ("e1-observation" if row["condition"] in "EFG" else "raw")
    def snapshots(name):
        return [(measured / f"measurement-{tag}-{name}.txt").read_text()
                for tag in ("before", "after")]
    def vector(text, key):
        match = re.search(rf"^\s*{re.escape(key)}\s+(.*)$", text, re.M)
        return [int(field) for field in match[1].split() if field.isdigit()] if match else []
    fields = {}
    before, after = snapshots("stat")
    cpu = str(next(iter(row["irq"].values()))["affinity"])
    start, end = [vector(t, "cpu" + cpu) for t in (before, after)]
    diffs = [b - a for a, b in zip(start[:8], end[:8])]
    if sum(diffs) > 0:
        fields["irq_cpu_busy_pct"] = 100 * (sum(diffs) - diffs[3] - diffs[4]) / sum(diffs)
        fields["irq_cpu_hard_soft_pct"] = 100 * sum(diffs[5:7]) / sum(diffs)
    before, after = snapshots("interrupts")
    for queue, entry in row["irq"].items():
        cpus = len(re.findall(r"CPU\d+", before.splitlines()[0]))
        key = str(entry["irq"]) + ":"
        start, end = [vector(t, key)[:cpus] for t in (before, after)]
        if start and end and len(start) == len(end):
            observed = {str(i): b - a for i, (a, b) in enumerate(zip(start, end)) if b > a}
            fields[f"q{queue}_irq_counts_by_cpu"] = json.dumps(observed, sort_keys=True)
    before, after = [read(measured / f"measurement-{tag}.json")["queues"] for tag in ("before", "after")]
    for queue in (0, 1):
        key = f"ch{queue}_poll"
        if key in before and key in after and after[key] >= before[key]:
            fields[f"q{queue}_channel_poll_delta"] = after[key] - before[key]
    return fields

def rows_from(session):
    manifest = read(session / "manifest.json")
    cleanup = (session / "cleanup.json").is_file() and read(session / "cleanup.json").get("restored")
    for row in read(session / "runs.json"):
        path = session / row["run_id"]
        if row["valid"] and cleanup:
            verify_raw(row, path)
        tcp = row.get("tcp", {})
        counters = row.get("counters", {})
        result = {"session": session.name, "run_id": row["run_id"], "block": row["repeat"],
                  "start_utc": row["start_utc"], "condition": row["condition"],
                  "qualification": manifest["qualification"], "status": row["status"],
                  "valid": bool(row["valid"] and cleanup), "cleanup_verified": bool(cleanup),
                  "validation_error": row.get("error"), "raw_path": str(path),
                  "hashes": json.dumps(manifest["sha256"], sort_keys=True),
                  "channel_count": row.get("queue_count"), "xpm_bound_queue": row.get("xpm_bound_queue"),
                  "socket_mode": row.get("socket_mode"), "tcp_actual_queue": row.get("tcp_actual_queue"),
                  "tcp_direction": "generator to DUT" if row["condition"] != "G" else None,
                  "tcp_streams": 1 if row["condition"] != "G" else None,
                  "queue_irq_cpu": json.dumps(row.get("irq"), sort_keys=True),
                  "frame_bytes_with_fcs": manifest["frames_including_fcs"], "workload": "four-NF O2A",
                  "warmup_s": manifest["warmup_seconds"], "duration_s": manifest["duration_seconds"],
                  "tcp_receiver_mbps": tcp.get("receiver_mbps"),
                  "tcp_receiver_seconds": tcp.get("receiver_seconds"),
                  "tcp_sender_retransmits": tcp.get("sender_retransmits"),
                  "tcp_sender_retransmits_scope": tcp.get("sender_retransmits_scope"),
                  "tcp_window_offsets_s": json.dumps(tcp.get("offsets_from_generator_seconds"))}
        cpu = cpu_observations(row, path)
        for key in ("irq_cpu_busy_pct", "irq_cpu_hard_soft_pct", "q0_irq_counts_by_cpu",
                    "q1_irq_counts_by_cpu", "q0_channel_poll_delta", "q1_channel_poll_delta"):
            result[key] = cpu.get(key)
        for key in METRICS:
            if key not in result:
                result[key] = row.get(key) if key.startswith("xpm_") else counters.get(key)
        result["missing_metrics"] = "; ".join(k for k in METRICS if result[k] is None)
        yield result

def save_csv(path, records):
    if not records:
        return
    with path.open("w", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows({k: "NA" if v is None else v for k, v in row.items()} for row in records)

def stats(values):
    return (median(values), min(values), max(values)) if values else (None, None, None)

def ratio(x, y):
    return x / y if x is not None and y not in (None, 0) else None

def difference(x, y):
    return x - y if x is not None and y is not None else None

def build_contrasts(group):
    def metric(label, key):
        return group.get(label, {}).get(key)
    def tcp(label):
        return metric(label, "tcp_receiver_mbps")
    def xpm(label):
        return metric(label, "xpm_delivered_mpps")
    offered = [metric(label, "xpm_offered_mpps") for label in "EFG"]
    matched = all(value is not None and value > 0 for value in offered) and (
        max(offered) / min(offered) - 1 <= 0.005)
    ratios = {"A/B TCP": ratio(tcp("A"), tcp("B")), "C/A TCP": ratio(tcp("C"), tcp("A")),
              "D/B TCP": ratio(tcp("D"), tcp("B")), "E/C TCP": ratio(tcp("E"), tcp("C")),
              "F/D TCP": ratio(tcp("F"), tcp("D")),
              "E/G XPM goodput": ratio(xpm("E"), xpm("G")) if matched else None,
              "F/G XPM goodput": ratio(xpm("F"), xpm("G")) if matched else None}
    ratios["(C/A)/(D/B) TCP"] = ratio(ratios["C/A TCP"], ratios["D/B TCP"])
    ratios["(E/C)/(F/D) TCP"] = ratio(ratios["E/C TCP"], ratios["F/D TCP"])
    contrasts = [(k, "ratio", v) for k, v in ratios.items()]
    for left in "EF":
        for key, unit in (("xpm_loss_pct", "percentage points"),
                          ("xpm_p99_us", "microseconds"),
                          ("rx_out_of_buffer", "events")):
            value = difference(metric(left, key), metric("G", key)) if matched else None
            contrasts.append((f"{left}-G {key}", unit, value))
    return contrasts

def fmt(value):
    return "NA" if value is None else f"{value:.6g}"

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--e1", type=Path, required=True)
    args = parser.parse_args()
    root = args.e1.resolve()
    valid_sessions = sorted(path.parent for path in (root / "raw").glob("*/manifest.json"))
    qualification = sorted(path.parent for path in (root / "qualification").glob("*/manifest.json"))
    rows = [row for session in valid_sessions + qualification for row in rows_from(session)]
    save_csv(root / "coexistence_runs.csv", rows)
    primary = [row for row in rows if not row["qualification"]]
    validated = [row for row in primary if row["valid"]]
    summary = []
    for label in CONDITIONS:
        attempts = [row for row in primary if row["condition"] == label]
        valid = [row for row in validated if row["condition"] == label]
        for key in METRICS:
            values = [row[key] for row in valid if row[key] is not None]
            med, lo, hi = stats(values)
            summary.append(dict(condition=label, metric=key, attempted=len(attempts),
                                valid=len(valid), n=len(values), median=med, minimum=lo, maximum=hi))
    save_csv(root / "coexistence_summary.csv", summary)
    blocks = {}
    for row in validated:
        key = (row["session"], row["block"])
        group = blocks.setdefault(key, {})
        if row["condition"] in group:
            raise ValueError(f"Duplicate validated condition in block {key}")
        group[row["condition"]] = row
    contrasts = []
    for (session, block), group in sorted(blocks.items()):
        for contrast, units, value in build_contrasts(group):
            contrasts.append(dict(session=session, block=block, contrast=contrast, units=units,
                value=value, degradation_pct=(100 * (1 - value) if units == "ratio" and value is not None else None)))
    save_csv(root / "coexistence_contrasts.csv", contrasts)
    text = ["# E1 coexistence summary", "",
            f"**{len(validated)} valid measurements out of 21 required.** "
            f"{len(primary)} matrix attempts and {len(rows)-len(primary)} separately recorded qualification attempts.", "",
            "| Condition | Valid | Attempted | TCP receiver Mbps | XPM delivered Mpps | XPM unintended loss (%) |",
            "|---|---:|---:|---:|---:|---:|"]
    for label, meaning in CONDITIONS.items():
        selected = {r["metric"]: r for r in summary if r["condition"] == label}
        def cell(key):
            row = selected[key]
            return "NA" if not row["n"] else (
                f"{fmt(row['median'])} [{fmt(row['minimum'])}, {fmt(row['maximum'])}]")
        contact = selected["tcp_receiver_mbps"]
        text.append(f"| {label} {meaning} | {contact['valid']} | {contact['attempted']} | "
                    f"{cell('tcp_receiver_mbps')} | {cell('xpm_delivered_mpps')} | {cell('xpm_loss_pct')} |")
    text += ["", "Rates are median [minimum, maximum]. Ratios use matched blocks only.", "",
             "| Paired contrast | Valid pairs | Median [minimum, maximum] | Median degradation (%) |",
             "|---|---:|---:|---:|"]
    for contrast, units, _ in build_contrasts({}):
        entries = [r for r in contrasts if r["contrast"] == contrast and r["value"] is not None]
        med, lo, hi = stats([r["value"] for r in entries])
        degradation = median(r["degradation_pct"] for r in entries) if entries and units == "ratio" else None
        intervals = "NA" if med is None else f"{fmt(med)} [{fmt(lo)}, {fmt(hi)}] {units}"
        text.append(f"| {contrast} | {len(entries)} | {intervals} | {fmt(degradation)} |")
    (root / "coexistence_summary.md").write_text("\n".join(text) + "\n")

if __name__ == "__main__":
    main()
