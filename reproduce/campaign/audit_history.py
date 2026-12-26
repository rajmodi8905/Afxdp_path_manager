#!/usr/bin/env python3
"""Recompute historical TCP receiver rates from source logs and saved windows."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
from statistics import median
import sys

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--archive", type=Path, required=True)
parser.add_argument("--harness", type=Path, required=True)
parser.add_argument("--output", type=Path, required=True)
args = parser.parse_args()
sys.path.insert(0, str(args.harness / "bench/p5"))
from sequencer import tcp_record


def read(path):
    return json.loads(path.read_text())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fmt(values):
    return dict(median=median(values), minimum=min(values), maximum=max(values)) if values else None


campaigns = (
    "e4-coexist", "e4-check/one-channel", "e4-check/tcp-queue", "e4-v2",
    "rerun-e4-e3-20261219T011030-2CwS/e4",
)
rows, states = [], {}
for name in campaigns:
    root = args.archive / name
    state_path = root / "sequencer-status.json"
    state = read(state_path)
    states[name] = {k: state.get(k) for k in
                    ("status", "started_utc", "updated_utc", "planned", "settings")}
    states[name]["manifest_sha256"] = sha(state_path)
    states[name]["points"] = len(state["points"])
    for record in state["points"]:
        point = record["point"]
        run = root / record["relative"]
        summary_path = run / "point.json"
        row = dict(campaign=name, run_id=record["relative"], case=point["case"],
                   repeat=point["repetition"], fraction=point["load_fraction"],
                   intended_pps=point["rate_pps"], frame_bytes=point["frame_size"],
                   exec_return=record["returncode"], receiver_mbps=None, receiver_seconds=None,
                   streams=None, tcp_reverse=None, omit_seconds=None, sender_retransmits=None,
                   queue_valid_for_exact_E1=False, receiver_sha256=None, sender_sha256=None,
                   offered_mpps=None, delivered_mpps=None, loss_pct=None, xpm_audit=None,
                   xpm_sha256=None, note=None)
        if summary_path.is_file():
            result = read(summary_path)
            row.update(offered_mpps=result["offered_mpps"], delivered_mpps=result["rx_mpps"],
                       loss_pct=result["loss_pct"],
                       xpm_audit=all(result[key] for key in
                                     ("correctness_pass", "generator_rate_pass", "cleanup_verified")),
                       xpm_sha256=sha(summary_path))
        if point["tcp"] and record.get("tcp"):
            receiver, sender = run / "iperf-server.json", run / "iperf-client.json"
            receiver_log = read(receiver)
            sender_log = read(sender)
            tcp = tcp_record(receiver_log, sender_log, record["iperf_launch_wall"],
                             *record["measured_window_wall"], margin=1.0)
            if abs(tcp["goodput_gbps"] - record["tcp"]["goodput_gbps"]) > 1e-9:
                raise ValueError(f"Archived TCP receiver goodput differs in {run}")
            setup = receiver_log["start"]["test_start"]
            row.update(receiver_mbps=tcp["goodput_gbps"] * 1000, receiver_seconds=tcp["seconds"],
                       streams=setup["num_streams"], tcp_reverse=setup["reverse"],
                       omit_seconds=setup["omit"], sender_retransmits=tcp["retransmits"],
                       receiver_sha256=sha(receiver), sender_sha256=sha(sender))
        if point["case"] == "tcp_xpm_idle":
            row["note"] = "Historical idle sent 1000 benchmark packets/s"
        rows.append(row)

args.output.mkdir(parents=True, exist_ok=True)
with (args.output / "historical_runs.csv").open("w", newline="") as stream:
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)

summary = {}
for name in campaigns:
    groups = {}
    for row in rows:
        if row["campaign"] == name:
            label = f'{row["case"]}-{row["fraction"]}'
            groups.setdefault(label, []).append(row)
    summary[name] = {label: {key: fmt([r[key] for r in group if r[key] is not None])
                             for key in ("receiver_mbps", "receiver_seconds", "offered_mpps",
                                         "delivered_mpps", "loss_pct")}
                     for label, group in groups.items()}
(args.output / "historical_summary.json").write_text(
    json.dumps(dict(manifests=states, groups=summary), indent=2) + "\n")
