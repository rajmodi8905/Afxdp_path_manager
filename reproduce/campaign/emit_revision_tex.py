#!/usr/bin/env python3
"""Export the audited 24 December revision measurements and TeX values."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
from statistics import median

CASES = ("onvm-64", "redirect-64", "classifier-64", "redirect-1518", "classifier-1518")
REVISION = "99941851cdab5c6653f6be50ebe61cbfcaebe633"


def read(path):
    return json.loads(path.read_text())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def write_csv(path, rows):
    require(bool(rows), f"No input rows for {path}")
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def evidence(directory, row):
    path = directory / row["evidence_file"]
    require(digest(path) == row["evidence_sha256"], f"Evidence hash changed: {path}")
    result = read(path)
    require(result == row["result"], f"Evidence differs from recorded result: {path}")
    return result


def identity(directory):
    metadata = read(directory / "metadata.json")
    manager = next(x for x in metadata["running_dut_executables"]
                   if Path(x["path"]).name == "onvm_mgr_combined")
    return dict(source_revision=metadata["implementation_git_sha"],
                manager_sha256=manager["sha256"])


def extract(root, inputs):
    forwarding = []
    for case in CASES:
        session = root / "regression" / case
        manifest = read(session / "manifest.json")
        for row in read(session / "runs.json"):
            point = session / Path(row["path"]).name
            result = evidence(point, row)
            require(row["status"] == "valid" and row["returncode"] == 0
                    and all(result[k] for k in ("correctness_pass", "cleanup_verified", "generator_rate_pass")),
                    f"Unaudited forwarding point: {point}")
            require(result["dut_queues"] == 1, f"Unexpected DUT queue count: {point}")
            forwarding.append(dict(case=case, build=row["label"], repeat=row["repeat"],
                target_pps=row["rate"], delivered_mpps=result["rx_mpps"],
                loss_pct=result["loss_pct"], offered_packets=result["offered_packets"],
                received_packets=result["received_packets"], kernel=manifest["kernel"],
                **identity(point), evidence_sha256=row["evidence_sha256"],
                run=str(point.relative_to(root))))
    recovery = []
    session = root / "c1"
    require(read(session / "complete.json")["count"] == 20, "Incomplete C1 campaign")
    series = read(session / "recovery-series.json")
    verified = {Path(row["path"]).name for row in series if row["recovery_verified"]}
    kernel = read(session / "manifest.json")["kernel"]
    for row in read(session / "runs.json"):
        if row["status"] != "fault-captured":
            continue
        point = session / Path(row["path"]).name
        evidence(point, row)
        audit_path = point / "recovery-audit.json"
        audit = read(audit_path)
        frame = audit["frame_accounting"]
        require(point.name in verified and audit["verified"] and row["cleanup_verified"]
                and audit["replacement_forwarded"] and audit["valid_receiver_measurement"]
                and frame["frame_audit"] and frame["unaccounted"] == frame["overcounted"] == 0,
                f"Recovery audit failed: {point}")
        t = audit["timeline"]
        recovery.append(dict(variant=row["variant"], repeat=row["repeat"], target_pps=row["rate"],
            signal=t["signal"], gap_ms=t["gap_ms"], kill_to_first_packet_ms=t["kill_to_first_packet_ms"],
            reclaim_ms=t["reclaim_ms"], restart_to_ready_ms=t["restart_to_ready_ms"],
            frame_unaccounted=frame["unaccounted"], frame_overcounted=frame["overcounted"],
            kernel=kernel, **identity(point), evidence_sha256=row["evidence_sha256"],
            recovery_audit_sha256=digest(audit_path), run=str(point.relative_to(root))))
    inputs.mkdir(parents=True, exist_ok=True)
    write_csv(inputs / "revision-forwarding.csv", forwarding)
    write_csv(inputs / "revision-recovery.csv", recovery)


def records(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def generate(inputs, out):
    forwarding = records(inputs / "revision-forwarding.csv")
    recovery = records(inputs / "revision-recovery.csv")
    require(len(forwarding) == 50 and len(recovery) == 20, "Unexpected number of revision trials")
    require(all(row["source_revision"] == REVISION for row in recovery)
            and all(row["source_revision"] == REVISION for row in forwarding if row["build"] == "new"),
            "Measured revision does not match the registered build")
    require(all(row["frame_unaccounted"] == row["frame_overcounted"] == "0" for row in recovery),
            "Unbalanced frame audit")
    values = {}
    def put(name, value, precision=3):
        values[name] = f"{value:.{precision}f}"
    for case in CASES:
        group = [row for row in forwarding if row["case"] == case]
        require(len(group) == 10 and len({row["target_pps"] for row in group}) == 1,
                f"Unmatched forwarding workload: {case}")
        put(f"rev-{case}-offered", int(group[0]["target_pps"]) / 1e6)
        for build in ("old", "new"):
            trials = [row for row in group if row["build"] == build]
            require({int(row["repeat"]) for row in trials} == set(range(1, 6)), f"Missing repeats: {case}/{build}")
            put(f"rev-{case}-{build}-rate", median(float(row["delivered_mpps"]) for row in trials))
            put(f"rev-{case}-{build}-loss", median(float(row["loss_pct"]) for row in trials))
    for name in ("gap_ms", "kill_to_first_packet_ms", "reclaim_ms", "restart_to_ready_ms"):
        samples = [float(row[name]) for row in recovery]
        key = name.removesuffix("_ms").replace("_", "-")
        for suffix, function in (("med", median), ("min", min), ("max", max)):
            put(f"rev-c1-{key}-{suffix}", function(samples), 2 if name == "reclaim_ms" else 1)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("% Generated by reproduce/campaign/emit_revision_tex.py\n" + "".join(
        rf"\expandafter\def\csname res@{name}\endcsname{{{value}}}" + "\n" for name, value in values.items()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, help="Original revision campaign directory, to extract inputs")
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.raw:
        extract(args.raw, args.inputs)
    generate(args.inputs, args.out)


if __name__ == "__main__":
    main()
