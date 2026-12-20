"""Export verified results used in the December benchmark revision."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import sys
from statistics import median

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paths import recorded_path


def read(path):
    return json.loads(path.read_text())


def check(condition, message):
    if not condition:
        raise ValueError(message)


def checked_point(path, expected):
    data = path.read_bytes()
    check(hashlib.sha256(data).hexdigest() == expected, f"Evidence hash changed for {path}")
    result = json.loads(data)
    check(all(result.get(k) for k in ("correctness_pass", "generator_rate_pass", "cleanup_verified")),
          f"Audit did not pass for {path}")
    return result


class Export:
    def __init__(self, campaign):
        self.campaign = campaign
        self.values = {}
        self.sources = {}

    def put(self, key, value, places, paths):
        self.values[key] = f"{value:.{places}f}"
        self.sources[key] = [os.path.relpath(path, self.campaign) for path in paths]

    def session(self, task, pointer="session-path.txt"):
        return recorded_path((self.campaign / task / pointer).read_text().strip(), self.campaign)

    def series(self, session):
        check((session / "complete.json").is_file(), f"Incomplete session {session}")
        return read(session / "runs.json")

    def points(self, rows):
        check(all(row["status"] == "valid" for row in rows), "Selected series has an invalid point")
        paths = [recorded_path(row["path"]) / row["evidence_file"] for row in rows]
        return [checked_point(p, r["evidence_sha256"]) for p, r in zip(paths, rows)], paths

    def pdr(self, rows, label):
        selected = [r for r in rows if r["label"] == label]
        points, paths = self.points(selected)
        check(len(points) == 5 and all(r["duration"] == 30 for r in selected)
              and max(p["loss_pct"] for p in points) <= .1, f"Invalid PDR group {label}")
        return points, paths

    def pdr_from_file(self, session, rows, name):
        path = session / f"{name}-pdr.json"
        attempts = read(path)["attempts"]
        return self.pdr(rows, f"{name}-confirm{len(attempts)-1}")

    def adapters(self):
        session = self.session("e2")
        state = read(session / "campaign-status.json")
        check(state["status"] == "complete" and len(state["cases"]) == 16, "Incomplete E2")
        rows = {r["relative"]: r for r in state["points"]}
        for key, case in state["cases"].items():
            size, profile = case["frame_size"], key.split("/")[0]
            for label, records in (("pdr", case["pdr"]["records"]), ("common", case["common_load_records"])):
                paths = [session / record / rows[record]["evidence_file"] for record in records]
                points = [checked_point(p, rows[r]["evidence_sha256"]) for p, r in zip(paths, records)]
                check(len(points) == 5 and all(rows[r]["classification"] == "valid" for r in records),
                      f"Invalid E2 cohort {profile} {size}")
                if label == "pdr":
                    check(max(p["loss_pct"] for p in points) <= .1, f"E2 PDR loss {profile} {size}")
                    self.put(f"e2-{profile}-{size}", median(p["rx_mpps"] for p in points), 3, paths)
                elif size == 1518:
                    self.put(f"e2-{profile}-{size}-cycles", median(p["cycles_per_packet"] for p in points) / 1000, 1, paths)
                    if profile == "xpm-redirect":
                        self.put("e2-common-1518", median(p["offered_mpps"] for p in points), 3, paths)
        recheck = self.session("e2", "recheck-session-path.txt")
        recheck_state = read(recheck / "campaign-status.json")
        check(recheck_state["status"] == "complete", "Incomplete E2 recheck")
        for size, target in ((64, 3617577), (1518, 3958587)):
            for profile in ("xpm-redirect", "adapter-fused"):
                selected = [r for r in recheck_state["points"] if r["identity"][0] == profile
                            and r["identity"][3:5] == [size, target] and r["classification"] == "valid"]
                paths = [recheck / r["relative"] / r["evidence_file"] for r in selected]
                points = [checked_point(p, r["evidence_sha256"]) for p, r in zip(paths, selected)]
                check(len(points) == 5, f"Missing E2 recheck cohort {profile} {size}")
                self.put(f"e2-recheck-{profile}-{size}-passing", sum(p["loss_pct"] <= .1 for p in points), 0, paths)

    def irq(self):
        session = self.session("e3")
        rows = self.series(session)
        audit_path = self.campaign / "e3/ingress-diagnostics.csv"
        with audit_path.open() as file:
            diagnostic = list(csv.DictReader(file))
        over_limit = {d["path"]: d for d in diagnostic if float(d["loss_pct"]) > .1}
        selected = [r for r in rows if r["path"] in over_limit]
        points, paths = self.points(selected)
        counts = [int(over_limit[r["path"]]["rx_out_of_buffer"]) for r in selected]
        ratios = [n / (p["offered_packets"] - p["received_packets"]) for n, p in zip(counts, points)]
        self.put("e3-over-limit", len(ratios), 0, [audit_path] + paths)
        self.put("e3-out-of-buffer-positive", sum(n > 0 for n in counts), 0, [audit_path] + paths)
        self.put("e3-ingress-median-ratio", median(ratios), 2, [audit_path] + paths)
        self.put("e3-ingress-low-ratio", min(ratios), 2, [audit_path] + paths)
        for size in (64, 128, 1024):
            for layout in ("shared", "split"):
                points, paths = self.pdr_from_file(session, rows, f"{layout}-{size}")
                self.put(f"e3-{layout}-{size}-pdr", median(p["rx_mpps"] for p in points), 3, paths)
        for rate in (3_200_000, 3_500_000):
            for layout in ("shared", "split"):
                selected = [r for r in rows if r["label"] == f"confirm-{layout}"
                            and r["size"] == 128 and r["rate"] == rate]
                points, paths = self.points(selected)
                check(len(points) == 3, f"Missing E3 IRQ repeats {layout} {rate}")
                self.put(f"e3-{layout}-{rate}-loss", median(p["loss_pct"] for p in points), 3, paths)
                diagnostics = [d for d in diagnostic if d["path"] in {r["path"] for r in selected}]
                self.put(f"e3-{layout}-{rate}-irq", median(float(d["ingress_irq_softirq_pct"]) for d in diagnostics),
                         1, [audit_path] + paths)
                self.put(f"e3-{layout}-{rate}-empty", sum(int(d["free_frames_min"]) == 0 for d in diagnostics),
                         0, [audit_path] + paths)
        medians, source_paths = [], []
        for mode in ("regular", "burst4", "burst8", "burst16", "burst32"):
            points, paths = self.points([r for r in rows if r["label"] == f"pacing-{mode}"])
            check(len(points) == 3 and min(p["loss_pct"] for p in points) > .1, f"Unexpected pacing gate {mode}")
            medians.append(median(p["loss_pct"] for p in points))
            source_paths.extend(paths)
        self.put("e3-pacing-loss-min", min(medians), 2, source_paths)
        self.put("e3-pacing-loss-max", max(medians), 2, source_paths)
        fine = self.session("e3", "fine-session-path.txt")
        fine_state = read(fine / "campaign-status.json")
        check(fine_state["status"] == "complete" and len(fine_state["points"]) == 28, "Incomplete E3 fine sweep")
        selected_128 = [r for r in fine_state["points"] if r["identity"][3] == 128 and r["classification"] == "valid"]
        evidence = [fine / r["relative"] / r["evidence_file"] for r in selected_128]
        points = [checked_point(p, r["evidence_sha256"]) for p, r in zip(evidence, selected_128)]
        check(len(points) == 4 and max(p["loss_pct"] for p in points) <= .1, "Unexpected E3 fine-sweep outcome")
        self.put("e3-fine-128-passing", len(points), 0, evidence)

    def concurrency(self):
        session = self.session("e4")
        rows = self.series(session)
        for chain in ("native", "onvm"):
            points, paths = self.pdr_from_file(session, rows, f"split-solo-{chain}")
            self.put(f"e4-{chain}-pdr", median(p["chains"][chain]["rx_mpps"] for p in points), 3, paths)
        for native, onvm in ((25, 25), (50, 50), (75, 75), (90, 90), (90, 25), (25, 90)):
            label = f"both-{native}pct" if native == onvm else f"both-native{native}-onvm{onvm}pct"
            points, paths = self.points([r for r in rows if r["label"] == label])
            check(len(points) == 3, f"Missing E4 cohort {label}")
            key = f"e4-{native}-{onvm}"
            self.put(f"{key}-total", median(sum(p["chains"][c]["rx_mpps"] for c in ("native", "onvm"))
                                            for p in points), 3, paths)
            for chain, fraction in (("native", native), ("onvm", onvm)):
                solos, solo_paths = self.points([r for r in rows if r["label"] == f"{chain}-{fraction}pct"])
                both = [p["chains"][chain] for p in points]
                solo = [p["chains"][chain] for p in solos]
                check(len(solo) == 3 and all(abs(a["offered_mpps"] / b["offered_mpps"] - 1) <= .005
                                            for a, b in zip(both, solo)), f"Unmatched E4 load {label} {chain}")
                self.put(f"{key}-{chain}-loss", max(p["loss_pct"] for p in both), 3, paths)
                self.put(f"{key}-{chain}-p99-delta", median(a["latency_p99_us"] - b["latency_p99_us"]
                                                          for a, b in zip(both, solo)), 1, paths + solo_paths)

    def crossing(self, task, session):
        rows = self.series(session)
        sizes = (64, 128, 256, 512, 1518) if task == "e5" else (64, 1518)
        for size in sizes:
            if task == "e6":
                artifacts = read(session / "manifest.json")
                manager = artifacts["settings"]["managers"][str(size)]
                generator = artifacts["artifacts"][artifacts["environment"]["BENCH_CAPACITY_GENERATOR"]]
                nf_binaries = {path: digest for path, digest in artifacts["artifacts"].items()
                               if Path(path).name in ("payload_scan", "aes_encrypt")}
                check(len(nf_binaries) == 2, "E6 workload manifest needs both upstream NF executables")
                for row in (r for r in rows if r["size"] == size and r["status"] == "valid"):
                    point = recorded_path(row["path"])
                    metadata = read(point / "metadata.json")
                    executables = {x["path"]: x["sha256"] for x in metadata["running_dut_executables"]}
                    check(executables.get(manager) == artifacts["artifacts"][manager]
                          and metadata["generator_binary_sha256"] == generator
                          and nf_binaries.items() <= executables.items(), f"E6 build mismatch {point}")
                    generation = read(point / "generator/result.json")
                    check(generation["payload_mismatches"] == generation["blocked_delivered_packets"]
                          == generation["warmup_blocked_delivered_packets"] == 0,
                          f"E6 policy or ciphertext mismatch {point}")
                    crossing = read(point / "raw/zero-copy-audit.json")
                    check(crossing["passed"] and crossing["crossing_handoff"] ==
                          ("copy" if row["env"]["BENCH_CROSSING_COPY"] == "1" else "zero-copy"),
                          f"E6 handoff audit mismatch {point}")
            record = read(session / f"copy-transfer-{size}-pdr.json")
            for mode in ("copy", "transfer"):
                iteration = len(record[mode]["attempts"]) - 1
                points, paths = self.pdr(rows, f"{mode}-{size}-confirm{iteration}")
                units, places = (1, 3) if task == "e5" else (1000, 2)
                delivered = median(p["rx_mpps"] for p in points)
                check(all(p["frame_size"] == size for p in points)
                      and delivered == record[mode]["delivered_mpps"], f"Mismatched {task} PDR {size} {mode}")
                self.put(f"{task}-{mode}-{size}-pdr", units * delivered, places, paths)
                if task == "e6":
                    self.put(f"e6-{mode}-{size}-offered", 1000 * median(p["offered_mpps"] for p in points), 2, paths)
                    payload_manifests = [p.parent / "raw/e5-traffic/manifest.json" for p in paths]
                    payload_sizes = {read(p)["files"]["expected"]["bytes"] for p in payload_manifests}
                    check(len(payload_sizes) == 1, f"E6 payload mismatch at {size} B")
                    payload_bytes = payload_sizes.pop()
                    self.put(f"e6-{mode}-{size}-payload", payload_bytes * median(p["rx_mpps"] for p in points),
                             2, paths + payload_manifests)
            if task == "e6":
                pairs, evidence = {}, []
                for mode in ("copy", "transfer"):
                    points, paths = self.points([r for r in rows if r["size"] == size and
                                                 r["label"] == f"real-nfs-{mode}"])
                    check(len(points) == 5 and all(p["e5_accounting"]["blocked_delivered_packets"] == 0
                                                  for p in points), f"Invalid E6 common-load cohort {size} {mode}")
                    pairs[mode] = points
                    evidence.extend(paths)
                paired = list(zip(pairs["transfer"], pairs["copy"]))
                check(all(abs(a["offered_mpps"] / b["offered_mpps"] - 1) <= .005 for a, b in paired),
                      f"Unmatched E6 common offered load {size}")
                self.put(f"e6-{size}-common-offered", 1000 * median(p["offered_mpps"] for p in pairs["transfer"]), 0, evidence)
                self.put(f"e6-{size}-max-loss", max(p["loss_pct"] for p in pairs["copy"] + pairs["transfer"]), 3, evidence)
                for field, label in (("latency_p99_us", "p99"), ("cycles_per_packet", "cycles"),
                                     ("cache_misses_per_packet", "misses")):
                    changes = [100 * (a[field] / b[field] - 1) for a, b in paired]
                    self.put(f"e6-{size}-{label}-delta", median(changes), 1, evidence)
                    self.put(f"e6-{size}-{label}-min", min(changes), 1, evidence)
                    self.put(f"e6-{size}-{label}-max", max(changes), 1, evidence)
        if task == "e5":
            pairing = self.campaign / "e5/paired-common-load.csv"
            with pairing.open() as file:
                pairs = list(csv.DictReader(file))
            for size in (256, 512):
                cohort = [r for r in pairs if int(r["frame_bytes"]) == size]
                evidence = [recorded_path(r[name]) / "point.json"
                            for r in cohort for name in ("transfer_run", "copy_run")]
                check(len(cohort) == 5, f"Missing E5 common-load cohort {size}")
                self.put(f"e5-{size}-common-rate", median(float(r["offered_pps"]) for r in cohort) / 1e6,
                         3, [pairing] + evidence)
                for key, label in (("cache_misses_per_packet", "miss"), ("rtt_p99_us", "p99")):
                    self.put(f"e5-{size}-{label}-change",
                             median(float(r[f"transfer_minus_copy_{key}"]) for r in cohort), 2, [pairing] + evidence)

    def workload_stages(self, session, destination):
        rows = self.series(session)
        output = []
        for size in (64, 1518):
            selected = [r for r in rows if r["size"] == size and r["status"] == "valid"
                        and r["label"].endswith("-survey") and r["result"]["loss_pct"] > .1]
            points, paths = self.points(selected)
            check(len(points) > 0, f"No valid E6 overload surveys at {size} B")
            logs = [p.parent / "raw/manager.log" for p in paths]
            matching, depths = [], []
            for point, log in zip(points, logs):
                raw = log.read_bytes()
                services = {1: [], 2: []}
                for line in raw.splitlines():
                    if line.startswith(b'{"onvm_nf":'):
                        nf = json.loads(line)
                        services[nf["service"]].append(nf)
                scanner, aes = services[1], services[2]
                check(scanner and aes, f"Missing E6 service statistics in {log}")
                near_full = max(r["rx_ring_depth"] for r in aes)
                depths.append(near_full)
                signature = scanner[-1]["tx_drops"] == aes[-1]["rx_drops"] > 0 and aes[-1]["tx_drops"] == 0
                if signature:
                    matching.append(point)
                output.append(dict(run=log.parent.parent.name, frame_bytes=size, offered_kpps=1000 * point["offered_mpps"],
                                   delivered_kpps=1000 * point["rx_mpps"], loss_pct=point["loss_pct"],
                                   scanner_tx_drop=scanner[-1]["tx_drops"], aes_rx_drop=aes[-1]["rx_drops"],
                                   aes_tx_drop=aes[-1]["tx_drops"], aes_max_rx_depth=near_full,
                                   matching_stage_drops=signature, manager_log_sha256=hashlib.sha256(raw).hexdigest()))
            self.put(f"e6-{size}-overload-count", len(points), 0, paths + logs)
            self.put(f"e6-{size}-overload-stage-count", len(matching), 0, paths + logs)
            self.put(f"e6-{size}-overload-delivery-min", 1000 * min(p["rx_mpps"] for p in points), 2, paths + logs)
            self.put(f"e6-{size}-overload-delivery-max", 1000 * max(p["rx_mpps"] for p in points), 2, paths + logs)
            self.put(f"e6-{size}-max-ring-min", min(depths), 0, logs)
            self.put(f"e6-{size}-max-ring-max", max(depths), 0, logs)
        with (destination / "remaining-e6-stage.csv").open("w", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=output[0])
            writer.writeheader()
            writer.writerows(output)

    def recovery_and_model(self):
        recovery = self.session("c1")
        measurements = read(recovery / "recovery-series.json")
        check(len(measurements) == 20 and all(r["recovery_verified"] for r in measurements), "Incomplete C1")
        audits = [recorded_path(r["path"]) / "recovery-audit.json" for r in measurements]
        details = [read(p) for p in audits]
        check(all(a["verified"] and a["frame_accounting"]["unaccounted"] == 0 for a in details), "Invalid C1 audit")
        gaps = [a["timeline"]["gap_ms"] / 1000 for a in details]
        for suffix, metric in (("min", min), ("med", median), ("max", max)):
            self.put(f"c1-gap-{suffix}", metric(gaps), 3, audits)
        self.put("c1-reclaim-med", median(a["timeline"]["reclaim_ms"] for a in details), 2, audits)
        control = self.campaign / "c1/forwarding-overhead.csv"
        with control.open() as file:
            pairs = list(csv.DictReader(file))
        check(len(pairs) == 4, "Missing C1 forwarding controls")
        paths = [recorded_path(row[mode]) for row in pairs for mode in ("baseline", "repaired")]
        self.put("c1-control-abs-cycle", max(abs(float(r["after_minus_before_cycles_per_packet"])) for r in pairs),
                 1, [control] + paths)
        model = self.session("m1")
        rows = self.series(model)
        expected = read(model / "heldout-predictions.json")
        for spin in (250, 400):
            points, paths = self.pdr_from_file(model, rows, f"native-spin-{spin}")
            rate = median(p["rx_mpps"] for p in points)
            prediction = expected["predictions"][str(spin)]["h3"]
            self.put(f"m1-{spin}-rate", rate, 3, paths)
            self.put(f"m1-{spin}-h3", prediction, 3, [model / "heldout-predictions.json"])
            self.put(f"m1-{spin}-h3-error", abs(100 * (rate / prediction - 1)), 1,
                     paths + [model / "heldout-predictions.json"])

    def save(self, destination, name):
        tex = "% Generated by analysis/remaining_results.py\n"
        tex += "".join(f"\\expandafter\\def\\csname res@{key}\\endcsname{{{value}}}\n"
                       for key, value in self.values.items())
        (destination / f"{name}.tex").write_text(tex)
        (destination / f"{name}-provenance.json").write_text(json.dumps(self.sources, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--campaign", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--e6", action="store_true", help="also require and export the completed E6 session")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    export = Export(args.campaign.resolve())
    export.adapters()
    export.irq()
    export.concurrency()
    export.crossing("e5", export.session("e5"))
    export.recovery_and_model()
    export.save(args.output, "remaining")
    if args.e6:
        workload = Export(args.campaign.resolve())
        session = workload.session("e6", "resume-session-path.txt")
        workload.crossing("e6", session)
        workload.workload_stages(session, args.output)
        workload.save(args.output, "remaining-e6")


if __name__ == "__main__":
    main()
