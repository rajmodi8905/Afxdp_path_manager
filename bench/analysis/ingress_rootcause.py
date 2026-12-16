#!/usr/bin/env python3
"""Classify NIC receive-buffer loss intervals by the buffer state behind them.

Input: one run directory (or its raw/ directory) holding
  raw/nic-series.jsonl          bench/common/nic_series.py (BENCH_NIC_SERIES=1)
  raw/ingress-series.csv[.gz]   manager built with -DAFXDP_PROFILE_INGRESS
  raw/ingress-profile.json      (optional) run summary of that manager
Both series use CLOCK_MONOTONIC on the DUT host.

A loss interval is a pair of consecutive NIC samples of the ingress port
whose rx_out_of_buffer counter increased. Because each NIC read happened
somewhere inside its ethtool call, the interval's window is the superset
[previous call start, current call end]. Every manager sample of the
ingress socket inside the window is summarised, and the interval gets one
primary class, tested in this order:

  umem_exhaustion   the home pool was (nearly) empty: min free frames <=
                    --free-low, or a refill found fewer free frames than it
                    needed, or the allocator fell short
  fill_starvation   frames were free but the kernel lacked Fill descriptors:
                    min Fill occupancy <= --fill-low, or the socket's
                    rx_fill_ring_empty_descs or mlx5 *xsk_buff_alloc_err rose
  kernel_servicing  free frames AND Fill descriptors were available
                    throughout, yet the receive queue ran dry: the driver /
                    NAPI did not turn available descriptors into receive
                    WQEs in time (or the queue was too shallow for the
                    arrival pattern -- interventions separate the two)
  unobserved        no manager sample inside the window

and secondary flags: refill_lag (refill debt >= --debt-high while frames
were free), rx_backlog (RX ring occupancy >= --rx-high or rx_ring_full rose),
delayed_return (frames outside the home pool >= --held-high of the slice),
burst (peak 1-sample manager receive rate >= --burst-factor x the window
median or x the whole run's median; sub-sample bursts are invisible at the
sampling period and need the interventions of the plan). Loss-free intervals get the same statistics, so the report can show
whether a state separates loss from no-loss intervals; a class is a
description of the state at loss time, not by itself a proof of cause.

Output: JSON (stdout or --output) with per-interval records, class totals
(by interval count and by rx_out_of_buffer drops), loss vs no-loss medians,
and residence/Little's-law summaries.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import io
import json
import re
import statistics
import sys
from pathlib import Path

U32 = 1 << 32
OOB = "rx_out_of_buffer"
PACKET_COUNTERS = ("rx_packets_phy", "rx_vport_unicast_packets", "rx_packets")
XSK_ALLOC_ERR = re.compile(r"^rx\d*_xsk_buff_alloc_err$")
NAPI_POLL = re.compile(r"^ch\d+_poll$")
DEFAULTS = dict(free_low=256, fill_low=64, debt_high=1024, rx_high=0.5,
                held_high=0.5, burst_factor=2.0, fill_ring=8192)
CLASSES = ("umem_exhaustion", "fill_starvation", "kernel_servicing", "unobserved")


def ring_occupancy(producer: int, consumer: int) -> int:
    return (producer - consumer) % U32


def open_text(path: Path):
    if path.suffix == ".gz":
        return io.TextIOWrapper(gzip.open(path, "rb"), encoding="utf-8")
    return path.open(encoding="utf-8")


def find(raw: Path, name: str) -> Path | None:
    for candidate in (raw / name, raw / (name + ".gz")):
        if candidate.exists():
            return candidate
    return None


def load_manager(path: Path, socket: str) -> list[dict]:
    rows = []
    with open_text(path) as stream:
        for row in csv.DictReader(stream):
            if row["socket"] != socket:
                continue
            values = {k: (v if k == "socket" else int(v)) for k, v in row.items()}
            values["fill_occ"] = ring_occupancy(values["fill_prod"], values["fill_cons"])
            values["rx_occ"] = ring_occupancy(values["rx_prod"], values["rx_cons"])
            values["tx_occ"] = ring_occupancy(values["tx_prod"], values["tx_cons"])
            values["cq_occ"] = ring_occupancy(values["cq_prod"], values["cq_cons"])
            values["held"] = values["slice_frames"] - values["free_frames"]
            rows.append(values)
    rows.sort(key=lambda r: r["mono_ns"])
    return rows


def load_nic(path: Path, iface: str) -> tuple[dict, list[dict]]:
    header, samples = {}, []
    with open_text(path) as stream:
        for line in stream:
            if not line.strip():
                continue
            record = json.loads(line)
            if record.get("kind") == "header":
                header = record
            elif record.get("kind") == "sample" and record.get("iface") == iface:
                samples.append(record)
    samples.sort(key=lambda s: s["seq"])
    return header, samples


def counter_delta(prev: dict, cur: dict, name: str) -> int | None:
    a, b = prev["counters"].get(name), cur["counters"].get(name)
    return None if a is None or b is None else b - a


def matching_delta(prev: dict, cur: dict, pattern: re.Pattern) -> int | None:
    names = [n for n in cur["counters"] if pattern.match(n) and n in prev["counters"]]
    if not names:
        return None
    return sum(cur["counters"][n] - prev["counters"][n] for n in names)


def window_rows(rows: list[dict], start: int, end: int) -> list[dict]:
    return [r for r in rows if start <= r["mono_ns"] <= end]


def bracket_delta(rows: list[dict], start: int, end: int, field: str) -> int | None:
    """Cumulative counter change across the window, from the last manager
    sample at/before start to the first at/after end (superset)."""
    before = [r for r in rows if r["mono_ns"] <= start]
    after = [r for r in rows if r["mono_ns"] >= end]
    first = before[-1] if before else (rows[0] if rows else None)
    last = after[0] if after else (rows[-1] if rows else None)
    if first is None or last is None or field not in first:
        return None
    return last[field] - first[field]


def receive_rates(rows: list[dict]) -> list[float]:
    rates = []
    for a, b in zip(rows, rows[1:]):
        dt = b["mono_ns"] - a["mono_ns"]
        if dt > 0:
            rates.append((b["rx_packets"] - a["rx_packets"]) * 1e9 / dt)
    return rates


def interval_state(rows, start, end, prev, cur, limits, run_median_pps=None) -> dict:
    inside = window_rows(rows, start, end)
    state: dict = {"manager_samples": len(inside)}
    deltas = {
        "refill_short_pool": "refill_short_pool", "refill_short_ring": "refill_short_ring",
        "allocator_exhausted": "allocator_exhausted",
        "xdp_fill_empty": "xdp_rx_fill_ring_empty_descs",
        "xdp_rx_ring_full": "xdp_rx_ring_full", "xdp_rx_dropped": "xdp_rx_dropped",
        "rx_batches": "rx_batches", "rx_limited": "rx_limited",
        "manager_rx_packets": "rx_packets",
    }
    for key, field in deltas.items():
        state[key] = bracket_delta(rows, start, end, field)
    state["driver_xsk_alloc_err"] = matching_delta(prev, cur, XSK_ALLOC_ERR)
    state["napi_polls"] = matching_delta(prev, cur, NAPI_POLL)
    if not inside:
        return state
    slice_frames = inside[0]["slice_frames"]
    state.update(
        free_min=min(r["free_frames"] for r in inside),
        free_mean=statistics.fmean(r["free_frames"] for r in inside),
        fill_occ_min=min(r["fill_occ"] for r in inside),
        fill_occ_mean=statistics.fmean(r["fill_occ"] for r in inside),
        rx_occ_max=max(r["rx_occ"] for r in inside),
        debt_max=max(r["refill_debt"] for r in inside),
        held_max=max(r["held"] for r in inside),
        held_fraction_max=max(r["held"] for r in inside) / slice_frames if slice_frames else None,
        driver_held_est_max=max(limits["fill_ring"] - r["refill_debt"] - r["fill_occ"] - r["rx_occ"]
                                for r in inside),
    )
    rates = receive_rates(window_rows(rows, start - 1, end + 1))
    if rates:
        median = statistics.median(rates)
        state["rx_rate_peak_pps"] = max(rates)
        state["rx_rate_median_pps"] = median
        # within-window (ms-scale) and against the whole run's median
        state["burst_ratio_window"] = max(rates) / median if median > 0 else None
        state["burst_ratio_run"] = (max(rates) / run_median_pps
                                    if run_median_pps else None)
        ratios = [r for r in (state["burst_ratio_window"], state["burst_ratio_run"])
                  if r is not None]
        state["burst_ratio"] = max(ratios) if ratios else None
    if state.get("rx_batches"):
        state["rx_full_batch_fraction"] = (state["rx_limited"] or 0) / state["rx_batches"]
    return state


def positive(value) -> bool:
    return value is not None and value > 0


def classify(state: dict, limits: dict, rx_ring: int) -> tuple[str, list[str]]:
    if not state.get("manager_samples"):
        return "unobserved", []
    flags = []
    if state["debt_max"] >= limits["debt_high"] and state["free_min"] > limits["free_low"]:
        flags.append("refill_lag")
    if state["rx_occ_max"] >= limits["rx_high"] * rx_ring or positive(state.get("xdp_rx_ring_full")):
        flags.append("rx_backlog")
    if state.get("held_fraction_max") is not None and state["held_fraction_max"] >= limits["held_high"]:
        flags.append("delayed_return")
    if state.get("burst_ratio") is not None and state["burst_ratio"] >= limits["burst_factor"]:
        flags.append("burst")
    if (state["free_min"] <= limits["free_low"] or positive(state.get("refill_short_pool"))
            or positive(state.get("allocator_exhausted"))):
        return "umem_exhaustion", flags
    if (state["fill_occ_min"] <= limits["fill_low"] or positive(state.get("xdp_fill_empty"))
            or positive(state.get("driver_xsk_alloc_err"))):
        return "fill_starvation", flags
    return "kernel_servicing", flags


def nic_rate(prev, cur) -> float | None:
    for name in PACKET_COUNTERS:
        delta = counter_delta(prev, cur, name)
        if delta is not None:
            dt = ((cur["t_mono_start_ns"] + cur["t_mono_end_ns"])
                  - (prev["t_mono_start_ns"] + prev["t_mono_end_ns"])) / 2
            return delta * 1e9 / dt if dt > 0 else None
    return None


def log2_percentiles(bins: list[list[int]], tsc_hz: float, fractions=(0.5, 0.9, 0.99, 0.999)):
    """Percentiles of a log2 cycles histogram ([bin, low, high, count] rows),
    reported as the bucket's [low, high] in ns (no interpolation)."""
    total = sum(row[3] for row in bins)
    if not total or not tsc_hz:
        return {}
    result, running = {}, 0
    ordered = sorted(bins)
    targets = list(fractions)
    for b, low, high, count in ordered:
        running += count
        while targets and running >= targets[0] * total:
            result[f"p{targets[0] * 100:g}"] = {"low_ns": low * 1e9 / tsc_hz,
                                                "high_ns": (high + 1) * 1e9 / tsc_hz}
            targets.pop(0)
    return result


def median_of(records: list[dict], key: str):
    """Median of a state statistic (or of a top-level record field)."""
    values = [r.get(key, r["state"].get(key)) for r in records]
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


def analyze(raw: Path, iface: str, socket: str, limits: dict) -> dict:
    nic_path = find(raw, "nic-series.jsonl")
    series_path = find(raw, "ingress-series.csv")
    if nic_path is None or series_path is None:
        missing = [n for n, p in (("nic-series.jsonl", nic_path),
                                  ("ingress-series.csv", series_path)) if p is None]
        raise FileNotFoundError(f"missing in {raw}: {', '.join(missing)}")
    profile = {}
    profile_path = raw / "ingress-profile.json"
    if profile_path.exists():
        profile = json.loads(profile_path.read_text(encoding="utf-8"))
    limits = dict(limits)
    config = profile.get("config", {})
    limits["fill_ring"] = config.get("fill_ring", limits["fill_ring"])
    rx_ring = config.get("rx_ring", 8192)
    rows = load_manager(series_path, socket)
    header, samples = load_nic(nic_path, iface)
    if len(samples) < 2:
        raise ValueError(f"fewer than two NIC samples for {iface}")
    if OOB not in samples[0]["counters"]:
        raise ValueError(f"{iface} samples carry no {OOB} counter")
    all_rates = receive_rates(rows)
    run_median = statistics.median(all_rates) if all_rates else None
    intervals = []
    for prev, cur in zip(samples, samples[1:]):
        start, end = prev["t_mono_start_ns"], cur["t_mono_end_ns"]
        drops = counter_delta(prev, cur, OOB)
        state = interval_state(rows, start, end, prev, cur, limits, run_median)
        record = {"seq": cur["seq"], "window_start_ns": start, "window_end_ns": end,
                  "rx_out_of_buffer": drops, "nic_rx_pps": nic_rate(prev, cur),
                  "state": state}
        if drops and drops > 0:
            record["class"], record["flags"] = classify(state, limits, rx_ring)
        intervals.append(record)
    loss = [r for r in intervals if r.get("class")]
    clean = [r for r in intervals if not r.get("class")]
    totals = {name: {"intervals": 0, "drops": 0} for name in CLASSES}
    flag_totals: dict[str, dict] = {}
    for record in loss:
        totals[record["class"]]["intervals"] += 1
        totals[record["class"]]["drops"] += record["rx_out_of_buffer"]
        for flag in record["flags"]:
            entry = flag_totals.setdefault(flag, {"intervals": 0, "drops": 0})
            entry["intervals"] += 1
            entry["drops"] += record["rx_out_of_buffer"]
    keys = ("free_min", "fill_occ_min", "rx_occ_max", "debt_max", "held_fraction_max",
            "driver_held_est_max", "burst_ratio", "rx_full_batch_fraction", "nic_rx_pps")
    comparison = {key: {"loss_median": median_of(loss, key),
                        "no_loss_median": median_of(clean, key)} for key in keys}
    result = {
        "schema": "ingress-rootcause/1", "run": str(raw), "iface": iface, "socket": socket,
        "limits": limits, "nic_interval_ms": header.get("interval_ms"),
        "manager_samples": len(rows), "nic_samples": len(samples),
        "intervals": len(intervals), "loss_intervals": len(loss),
        "rx_out_of_buffer_total": sum(r["rx_out_of_buffer"] or 0 for r in intervals),
        "class_totals": totals, "flag_totals": flag_totals,
        "loss_vs_no_loss": comparison, "records": intervals,
    }
    tsc_hz = profile.get("clocks", {}).get("tsc_hz_measured") or 0
    sock = profile.get("sockets", {}).get(socket)
    if sock:
        residence = sock["residence"]
        result["residence"] = {
            "stamped": residence["stamped"], "returned": residence["returned"],
            "overwritten": residence["overwritten"],
            "observed_fraction": residence["returned"] / residence["stamped"]
            if residence["stamped"] else None,
            "percentiles": log2_percentiles(residence["cycles_hist"]["bins"], tsc_hz),
        }
        result["refill"] = {k: v for k, v in sock["refill"].items() if not k.endswith("hist")}
    if rows and len(rows) > 1:
        span = rows[-1]["mono_ns"] - rows[0]["mono_ns"]
        rate = (rows[-1]["rx_packets"] - rows[0]["rx_packets"]) * 1e9 / span if span else 0
        held = statistics.fmean(r["held"] for r in rows)
        result["littles_law"] = {"mean_held_frames": held, "rx_pps": rate,
                                 "mean_residence_ns": held / rate * 1e9 if rate else None,
                                 "note": "includes frames held by the kernel (Fill, RQ, RX)"}
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run", type=Path, help="run directory or its raw/ directory")
    parser.add_argument("--iface", required=True, help="DUT ingress interface name")
    parser.add_argument("--socket", default="port1", choices=("port0", "port1"),
                        help="manager socket of that interface (O2A ingress: port1)")
    parser.add_argument("--output", type=Path)
    for key, value in DEFAULTS.items():
        parser.add_argument("--" + key.replace("_", "-"), type=type(value), default=value)
    args = parser.parse_args(argv)
    raw = args.run / "raw" if (args.run / "raw").is_dir() else args.run
    limits = {key: getattr(args, key) for key in DEFAULTS}
    result = analyze(raw, args.iface, args.socket, limits)
    text = json.dumps(result, indent=1, sort_keys=True)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
