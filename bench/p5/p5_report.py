#!/usr/bin/env python3
"""Turn P5 sequencer records into result tables (E3 concurrency, E4 coexistence)
and summarize E5 filtering accounting from an ndrpdr campaign.

  p5_report.py e3 --campaign DIR      # bench/p5/sequencer.py run --experiment e3
  p5_report.py e4 --campaign DIR      # bench/p5/sequencer.py run --experiment e4
  p5_report.py e5 --campaign DIR      # bench/review/ndrpdr.py --variants e5_throughput_o2a

Statistics are run-level: medians with min..max over the repetitions (five by
default); nothing is pooled across runs. A point that failed its audits is
listed and excluded, never silently averaged in.
"""
from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

METRICS = ("rx_mpps", "loss_pct", "latency_p50_us", "latency_p99_us")


def spread(values):
    values = [v for v in values if v is not None]
    if not values:
        return None
    return {"median": statistics.median(values), "min": min(values), "max": max(values), "n": len(values)}


def load_points(campaign: Path):
    state = json.loads((campaign / "sequencer-status.json").read_text())
    loaded = []
    for record in state["points"]:
        directory = campaign / record["relative"]
        path = directory / "point.json"
        if not path.exists():
            path = directory / "measurement-summary.json"
        summary = json.loads(path.read_text()) if path.exists() else None
        loaded.append((record, summary))
    return loaded


def summarize_e3(loaded):
    """Per size x load x chain: alone vs both, and both - alone medians."""
    groups, failed = {}, []
    for record, summary in loaded:
        point = record["point"]
        if summary is None or summary.get("errors") or record.get("returncode"):
            failed.append(record["relative"])
            continue
        for chain, values in summary["chains"].items():
            key = (point["frame_size"], point["load_fraction"], chain)
            mode = "both" if point["active"] == "both" else "alone"
            groups.setdefault(key, {}).setdefault(mode, []).append(values)
    rows = []
    for (size, fraction, chain), modes in sorted(groups.items()):
        row = {"frame_size": size, "load_fraction": fraction, "chain": chain}
        for mode in ("alone", "both"):
            runs = modes.get(mode, [])
            row[mode] = {m: spread([r.get(m) for r in runs]) for m in METRICS}
            row[mode]["offered_mpps"] = spread([r.get("offered_mpps") for r in runs])
        deltas = {}
        for metric in METRICS:
            a, b = row["alone"][metric], row["both"][metric]
            if a and b:
                deltas[metric] = {"both_minus_alone": b["median"] - a["median"],
                                  # Outside the alone runs' range: a difference not explained
                                  # by run-to-run spread at this repetition count.
                                  "outside_alone_range": not a["min"] <= b["median"] <= a["max"]}
        row["interference"] = deltas
        rows.append(row)
    return {"rows": rows, "failed_points": failed}


def tcp_retransmits(tcp):
    """(window-scoped, whole-run) retransmits of one record["tcp"].

    Records written before window scoping carry only the whole-run
    end.sum_sent figure in "retransmits" (no retransmits_scope); that value
    includes XDP attach/detach and generator transients, so it is reported
    as whole-run only and the window figure is unknown.
    """
    if tcp.get("retransmits_scope") == "measured_window":
        return tcp.get("retransmits"), tcp.get("retransmits_whole_run")
    return None, tcp.get("retransmits")


def summarize_e4(loaded):
    """XPM alone vs with TCP per size x load; TCP goodput per condition."""
    xpm, tcp, failed = {}, {}, []
    for record, summary in loaded:
        point = record["point"]
        if record.get("tcp_error"):
            failed.append(record["relative"] + ": " + record["tcp_error"])
        if point["case"] != "tcp_kernel_only" and (summary is None or summary.get("errors")
                                                   or record.get("returncode")):
            failed.append(record["relative"])
            continue
        if point["case"] in ("xpm_alone", "xpm_and_tcp"):
            xpm.setdefault((point["frame_size"], point["load_fraction"]), {}).setdefault(
                point["case"], []).append(summary)
        if point["tcp"] and record.get("tcp"):
            key = (point["case"], point["frame_size"], point["load_fraction"])
            tcp.setdefault(key, []).append(record["tcp"])
    rows = []
    for (size, fraction), cases in sorted(xpm.items()):
        row = {"frame_size": size, "load_fraction": fraction}
        for case in ("xpm_alone", "xpm_and_tcp"):
            row[case] = {m: spread([s.get(m) for s in cases.get(case, [])]) for m in METRICS}
        rows.append(row)
    tcp_rows = []
    for (case, size, fraction), runs in sorted(tcp.items(), key=lambda kv: (kv[0][0], kv[0][1] or 0, kv[0][2])):
        tcp_rows.append({"case": case, "frame_size": size, "load_fraction": fraction,
                         "goodput_gbps": spread([r.get("goodput_gbps") for r in runs]),
                         "retransmits": spread([tcp_retransmits(r)[0] for r in runs]),
                         "retransmits_per_s": spread([r.get("retransmits_per_s") for r in runs]),
                         "retransmits_whole_run": spread([tcp_retransmits(r)[1] for r in runs]),
                         "intervals_used": spread([r.get("intervals_used") for r in runs])})
    return {"xpm_rows": rows, "tcp_rows": tcp_rows, "failed_points": failed}


def summarize_e5(campaign: Path):
    """Accounting of every E5 point an ndrpdr campaign recorded."""
    state = json.loads((campaign / "campaign-status.json").read_text())
    rows = []
    for record in state["points"]:
        result = record["result"]
        accounting = result.get("e5_accounting")
        if not accounting:
            continue
        whole = accounting["whole_run"]
        rows.append({"relative": record["relative"], "phase": record["identity"][4],
                     "frame_size": record["identity"][1], "requested_pps": record["identity"][2],
                     "offered": accounting["offered_packets"], "expected": accounting["expected_packets"],
                     "delivered": accounting["received_packets"],
                     "intentional_filtered": accounting["intentional_filtered_packets"],
                     "unintended_loss": accounting["unintended_loss_packets"],
                     "unintended_loss_pct": accounting["unintended_loss_pct"],
                     "nf_policy_drops_whole_run": whole.get("nf_policy_drops"),
                     "unintended_loss_nf_reconciled_whole_run": whole.get("unintended_loss_nf_reconciled"),
                     "nf_drops_minus_blocked_frames": whole.get("nf_drops_minus_blocked_frames"),
                     "classification": record["classification"]})
    return {"points": rows, "cases": state.get("cases", {})}


def markdown(kind, summary):
    lines = []
    if kind == "e3":
        lines += ["| B | load | chain | alone Mpps | both Mpps | alone loss % | both loss % | alone p99 us | both p99 us | outside alone range |",
                  "|---:|---:|---|---:|---:|---:|---:|---:|---:|---|"]
        for r in summary["rows"]:
            g = lambda mode, m: (r[mode][m] or {}).get("median")
            flags = ",".join(m for m, d in r["interference"].items() if d["outside_alone_range"]) or "-"
            lines.append(f"| {r['frame_size']} | {r['load_fraction']} | {r['chain']} | {g('alone','rx_mpps')} | "
                         f"{g('both','rx_mpps')} | {g('alone','loss_pct')} | {g('both','loss_pct')} | "
                         f"{g('alone','latency_p99_us')} | {g('both','latency_p99_us')} | {flags} |")
    elif kind == "e4":
        if summary.get("settings"):
            lines += [f"Campaign settings: `{json.dumps(summary['settings'], sort_keys=True)}`", ""]
        lines += ["| B | load | XPM alone Mpps | XPM+TCP Mpps | alone loss % | +TCP loss % | alone p99 us | +TCP p99 us |",
                  "|---:|---:|---:|---:|---:|---:|---:|---:|"]
        for r in summary["xpm_rows"]:
            g = lambda case, m: (r[case][m] or {}).get("median")
            lines.append(f"| {r['frame_size']} | {r['load_fraction']} | {g('xpm_alone','rx_mpps')} | "
                         f"{g('xpm_and_tcp','rx_mpps')} | {g('xpm_alone','loss_pct')} | {g('xpm_and_tcp','loss_pct')} | "
                         f"{g('xpm_alone','latency_p99_us')} | {g('xpm_and_tcp','latency_p99_us')} |")
        lines += ["", "| TCP condition | B | load | goodput Gb/s (median, min..max) | retransmits (window) "
                  "| retransmits/s (window) | retransmits (whole run) |", "|---|---:|---:|---|---:|---:|---:|"]
        for r in summary["tcp_rows"]:
            g = r["goodput_gbps"] or {}
            m = lambda key: (r.get(key) or {}).get("median")
            lines.append(f"| {r['case']} | {r['frame_size']} | {r['load_fraction']} | "
                         f"{g.get('median')} ({g.get('min')}..{g.get('max')}) | {m('retransmits')} | "
                         f"{m('retransmits_per_s')} | {m('retransmits_whole_run')} |")
        lines += ["", "Goodput and window retransmits use only iperf3 intervals inside the generator's "
                  "measured window (1 s margin); the whole-run count includes XDP attach/detach and "
                  "generator start/stop transients."]
    else:
        lines += ["| point | B | phase | expected | delivered | intentional | unintended | unintended % | NF drops (run) | NF-reconciled unintended (run) |",
                  "|---|---:|---|---:|---:|---:|---:|---:|---:|---:|"]
        for r in summary["points"]:
            lines.append(f"| {r['relative']} | {r['frame_size']} | {r['phase']} | {r['expected']} | {r['delivered']} | "
                         f"{r['intentional_filtered']} | {r['unintended_loss']} | {r['unintended_loss_pct']} | "
                         f"{r['nf_policy_drops_whole_run']} | {r['unintended_loss_nf_reconciled_whole_run']} |")
    if summary.get("failed_points"):
        lines += ["", "Excluded (failed audits or unusable TCP records):"] + [f"- {p}" for p in summary["failed_points"]]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("e3", "e4", "e5"))
    parser.add_argument("--campaign", type=Path, required=True)
    args = parser.parse_args()
    campaign = args.campaign.resolve()
    summary = (summarize_e5(campaign) if args.kind == "e5" else
               (summarize_e3 if args.kind == "e3" else summarize_e4)(load_points(campaign)))
    if args.kind == "e4":
        # TCP queue separation, iperf3 CPUs and baseline generator rate of this campaign.
        summary["settings"] = json.loads((campaign / "sequencer-status.json").read_text()).get("settings")
    (campaign / f"p5-{args.kind}-summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    (campaign / f"p5-{args.kind}-summary.md").write_text(markdown(args.kind, summary))
    print(markdown(args.kind, summary))


if __name__ == "__main__":
    main()
