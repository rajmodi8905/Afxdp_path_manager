"""Analyze E3 measurements using the inherited ingress counter decoder."""
import csv
import json
from pathlib import Path
from statistics import median
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paths import HARNESS, recorded_path

sys.path.insert(0, str(HARNESS / "bench/analysis"))
from ingress_rootcause import find, load_manager, load_nic, log2_percentiles


def value(path):
    return json.loads(path.read_text())


def distribution(path, column):
    totals = {}
    with path.open() as stream:
        for row in csv.DictReader(stream):
            if row["kind"] == column:
                bucket = int(row["bucket"])
                totals[bucket] = totals.get(bucket, 0) + int(row["count"])
    return totals


def quantile(histogram, fraction):
    count = sum(histogram.values())
    if count == 0:
        return None
    current = 0
    for bucket, quantity in sorted(histogram.items()):
        current += quantity
        if current >= count * fraction:
            return bucket


def audit_run(raw):
    inputs = value(raw.parent / "metadata.json")["configuration"]
    ingress, egress = (inputs[key] for key in ("DUT_DPDK", "DUT_AF_XDP"))
    bounds = value(raw / "paper-efficiency.json")
    start, end = (bounds[key] for key in ("perf_enabled_monotonic_ns", "perf_disabled_monotonic_ns"))
    before = value(raw / "paper-nic-measurement-before.json")["interfaces"][ingress]["ethtool"]["statistics"]
    after = value(raw / "paper-nic-after.json")["interfaces"][ingress]["ethtool"]["statistics"]
    plan = value(raw / "capacity-resource-plan.json")["irq_plan"]
    irq_ingress = plan[ingress]["0"]["cpu"]
    irq_egress = plan[egress]["0"]["cpu"]
    cpu = value(raw / "paper-cpu-stat-snapshots.json")
    left, right = (cpu[name][str(irq_ingress)] for name in ("before", "after"))
    elapsed = [b-a for a,b in zip(left, right)]
    result = {"ingress_irq_cpu": irq_ingress, "egress_irq_cpu": irq_egress,
              "ingress_irq_softirq_pct": 100 * (elapsed[5] + elapsed[6]) / sum(elapsed[:8])}
    for key in ("rx_out_of_buffer", "rx0_xsk_buff_alloc_err", "rx0_xsk_xdp_redirect", "ch0_poll"):
        if key in before and key in after:
            result[key] = after[key] - before[key]
    source = find(raw, "ingress-series.csv")
    if source:
        profile = value(raw / "ingress-profile.json")
        ring_capacity = profile["config"]
        residence = profile["sockets"]["port1"]["residence"]
        result.update(source_residence_stamped=residence["stamped"], source_residence_returned=residence["returned"],
                      source_residence_overwritten=residence["overwritten"])
        percentiles = log2_percentiles(residence["cycles_hist"]["bins"], profile["clocks"]["tsc_hz_measured"])
        for key, bucket in percentiles.items():
            result[f"source_residence_{key}_low_ns"] = bucket["low_ns"]
            result[f"source_residence_{key}_high_ns"] = bucket["high_ns"]
        ring_bounds = {name: ring_capacity[key] for name,key in (
            ("fill_occ", "fill_ring"), ("rx_occ", "rx_ring"), ("tx_occ", "tx_ring"), ("cq_occ", "comp_ring"))}
        records = [r for r in load_manager(source, "port1") if start <= r["mono_ns"] <= end]
        if len(records) >= 2:
            result["samples_in_measurement"] = len(records)
            result["max_sample_gap_us"] = max((b["mono_ns"]-a["mono_ns"])/1e3
                                              for a,b in zip(records, records[1:]))
            for name in ("free_frames", "fill_occ", "rx_occ", "tx_occ", "cq_occ", "refill_debt"):
                values = [r[name] for r in records]
                if name in ring_bounds:
                    limit = ring_bounds[name]
                    result[f"{name}_out_of_bounds_samples"] = sum(v > limit for v in values)
                    values = [v for v in values if v <= limit]
                if values:
                    result.update({f"{name}_min": min(values), f"{name}_median": median(values),
                                   f"{name}_max": max(values)})
            for name in ("tx_completions", "fill_submitted", "refill_short_ring", "refill_short_pool"):
                result[name] = records[-1][name] - records[0][name]
            batches = records[-1]["rx_batches"] - records[0]["rx_batches"]
            entries = records[-1]["rx_entries"] - records[0]["rx_entries"]
            if batches > 0:
                result["rx_mean_productive_batch"] = entries / batches
        out = [r for r in load_manager(source, "port0") if start <= r["mono_ns"] <= end]
        if len(out) >= 2:
            result["egress_tx_completions"] = out[-1]["tx_completions"] - out[0]["tx_completions"]
            for name in ("tx_occ", "cq_occ"):
                limit = ring_bounds[name]
                values = [r[name] for r in out]
                result[f"egress_{name}_out_of_bounds_samples"] = sum(v > limit for v in values)
                values = [v for v in values if v <= limit]
                if values:
                    result[f"egress_{name}_median"] = median(values)
                    result[f"egress_{name}_max"] = max(values)
        _, nic = load_nic(raw / "nic-series.jsonl", ingress)
        inside = [sample for sample in nic if start <= sample["t_mono_start_ns"] <= end]
        result["nic_timing_samples"] = len(inside)
        if len(inside) >= 2:
            result["nic_sample_window_seconds"] = (
                inside[-1]["t_mono_start_ns"] - inside[0]["t_mono_start_ns"]) / 1e9
    shape = raw.parent / "generator/tx-shape.csv"
    if shape.is_file():
        batch = distribution(shape, "accepted_batch_packets")
        gap = distribution(shape, "preceding_enqueue_gap_half_us")
        if sum(batch.values()) == 0 or sum(batch.values()) != sum(gap.values()):
            raise ValueError(f"Inconsistent generator TX-shape sample counts in {shape}")
        result.update(tx_shape_sample_count=sum(batch.values()),
                      tx_batch_p50_packets=quantile(batch, .5), tx_batch_p95_packets=quantile(batch, .95),
                      tx_gap_p50_half_us_bucket=quantile(gap, .5), tx_gap_p95_half_us_bucket=quantile(gap, .95))
    return result


def summarize(rows, destination):
    results = []
    errors = []
    for row in rows:
        if row["status"] != "valid":
            continue
        try:
            raw = recorded_path(row["path"]) / "raw"
            evidence = audit_run(raw)
            results.append({"path": str(raw.parent), "label": row["label"], "frame_bytes": row["size"],
                            "repeat": row["repeat"], "offered_mpps": row["result"]["offered_mpps"],
                            "loss_pct": row["result"]["loss_pct"]} | evidence)
        except (OSError, KeyError, TypeError, ValueError, ZeroDivisionError) as error:
            errors.append({"path": row["path"], "diagnostic_error": str(error)})
    if results:
        names = list(dict.fromkeys(key for row in results for key in row))
        with (destination / "ingress-diagnostics.csv").open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=names, restval="NA")
            writer.writeheader()
            writer.writerows({k: "NA" if v is None else v for k,v in row.items()} for row in results)
    (destination / "ingress-coverage.json").write_text(json.dumps(
        {"diagnostics": len(results), "errors": errors}, indent=2) + "\n")
