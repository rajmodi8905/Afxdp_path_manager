#!/usr/bin/env python3
"""Identify E2 loss locations using release harness raw evidence."""
import argparse
from collections import defaultdict
import csv
import hashlib
import json
from pathlib import Path
from statistics import median


def read(path):
    return json.loads(path.read_text())


def json_lines(path):
    for line in path.read_text(errors="replace").splitlines():
        if line.startswith("{"):
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def analyze(base):
    state = read(base / "campaign-status.json")
    for record in state["points"]:
        if record["classification"] != "valid":
            continue
        point = base / record["relative"]
        evidence = point / record["evidence_file"]
        if hashlib.sha256(evidence.read_bytes()).hexdigest() != record["evidence_sha256"]:
            raise ValueError(f"Result changed at {evidence}")
        rate = read(evidence)
        if not rate["generator_rate_pass"] or not rate["correctness_pass"]:
            raise ValueError(f"Result failed audit at {evidence}")
        if not rate["offered_packets"]:
            continue
        raw = point / "raw"
        metadata = read(point / "metadata.json")
        iface = metadata["configuration"]["DUT_DPDK"]
        records = list(json_lines(raw / "manager.log"))
        latest = {row["port"]: row for row in records if "port" in row}
        cross = next((row for row in reversed(records) if row.get("crosschain_ready")), {})
        before = read(raw / "paper-nic-measurement-before.json")["interfaces"][iface]["ethtool"]["statistics"]
        after = read(raw / "paper-nic-after.json")["interfaces"][iface]["ethtool"]["statistics"]
        steering = read(raw / "state/capacity-steering.json")
        ingress_irq_cpu = steering["queue_plan"][iface]["0"]["cpu"]
        cpu_path = raw / "paper-cpu-stat-snapshots.json"
        irq_pct = None
        system_pct = None
        if cpu_path.is_file():
            samples = read(cpu_path)
            before_ticks = samples["before"][str(ingress_irq_cpu)]
            after_ticks = samples["after"][str(ingress_irq_cpu)]
            ticks = [right-left for left,right in zip(before_ticks, after_ticks)]
            if sum(ticks[:8]) > 0:
                irq_pct = 100*(ticks[5]+ticks[6])/sum(ticks[:8])
                system_pct = 100*ticks[2]/sum(ticks[:8])
        summary = dict(session=base.name, run=record["relative"], frame_bytes=rate["frame_size"],
                       offered_mpps=rate["offered_mpps"], delivered_mpps=rate["rx_mpps"],
                       loss_pct=rate["loss_pct"], measured_loss_packets=rate["offered_packets"]-rate["received_packets"],
                       irq_affinities_recorded=len(steering["irq_affinities"]), ingress_irq_cpu=ingress_irq_cpu,
                       ingress_hard_softirq_pct=irq_pct, ingress_system_pct=system_pct,
                       occupied_core_equivalents=rate.get("active_core_equivalents"),
                       cycles_per_delivered_packet=rate.get("cycles_per_packet"),
                       p99_us=rate.get("latency_p99_us"))
        for key in ("rx_out_of_buffer", "rx0_xsk_buff_alloc_err", "rx0_xsk_xdp_redirect", "ch0_poll"):
            summary[f"nic_{key}"] = after[key]-before[key] if key in before and key in after else None
        for socket, port in (("ingress", "port1"), ("egress", "port0")):
            for key in ("allocator_exhausted", "fill_exhausted", "rx_dropped", "tx_dropped",
                        "kernel_rx_dropped", "tx_completions", "outstanding_tx"):
                summary[f"socket_{socket}_{key}"] = latest.get(port, {}).get(key)
        for key in ("o2a_ring_full", "o2a_desc_exhausted", "o2a_import_drops", "o2a_depth"):
            summary[key] = cross.get(key)
        yield summary


def recheck_summary(base, path):
    plan = read(base / "recheck-plan.json")
    observations = defaultdict(list)
    for row in analyze(base):
        parts = row["run"].split("/")
        name = parts[-1]
        if "-independent-recheck-" not in name:
            continue
        offered = int(name.split("-")[-2])
        observations[parts[1], row["frame_bytes"], offered].append(row)
    combined = []
    for profile, size, target, repeats in plan["pairs"]:
        values = observations[profile, size, target]
        delivered = [row["delivered_mpps"] for row in values]
        loss = [row["loss_pct"] for row in values]
        combined.append(dict(profile=profile, frame_bytes=size, target_pps=target,
            planned_repeats=repeats, valid=len(values), within_threshold=sum(pct <= .1 for pct in loss),
            delivered_mpps_median=median(delivered) if delivered else "NA",
            loss_median_pct=median(loss) if loss else "NA", loss_min_pct=min(loss, default="NA"),
            loss_max_pct=max(loss, default="NA"),
            run_ids=";".join(row["run"] for row in values)))
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(combined[0]))
        writer.writeheader()
        writer.writerows(combined)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", action="append", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    rows = [row for base in args.session for row in analyze(base)]
    with args.output.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows({k: "NA" if v is None else v for k,v in row.items()} for row in rows)
    for base in args.session:
        if (base / "recheck-plan.json").exists():
            recheck_summary(base, args.output.with_name("recheck-summary.csv"))


if __name__ == "__main__":
    main()
