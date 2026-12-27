#!/usr/bin/env python3
"""Intentional filtering vs unintended loss for E5 at throughput (P5).

Two independent views are kept and compared:

* generator view (primary, measured phase only): the generator knows which
  flows carry the payload_scan signature. Expected deliveries are the offered
  frames of non-blocked flows; unintended loss = expected - delivered; PDR
  loss % = unintended / expected. Intentional filtering = blocked offered -
  blocked delivered, and any delivered blocked frame is a policy failure.
* NF view (whole run, warmup + measured, because NF counters cannot be split
  by phase): payload_scan's own drop counter (onvm_nflib "NF dropped", i.e.
  stats.act_drop). Unintended loss, NF-reconciled = generator-missing frames
  - NF policy drops. The difference between NF drops and blocked controlled
  frames is reported, never hidden: positive = drops of other frames (e.g.
  ambient non-IPv4 frames, which payload_scan also drops), negative = blocked
  frames lost before they reached the filter.
"""
from __future__ import annotations

import re
from pathlib import Path

NF_TAG = re.compile(r"^NF tag:\s*(\S+)\s*$", re.M)
NF_SERVICE = re.compile(r"^NF service ID:\s*(\d+)\s*$", re.M)
NF_DROPPED = re.compile(r"^NF dropped:\s*(\d+)\s*$", re.M)


def nf_summary(text: str) -> dict | None:
    """Last onvm_nflib activity summary in an NF's stdout, or None."""
    tags, services, drops = NF_TAG.findall(text), NF_SERVICE.findall(text), NF_DROPPED.findall(text)
    if not tags or not services or not drops:
        return None
    return {"tag": tags[-1], "service": int(services[-1]), "dropped": int(drops[-1])}


def payload_scan_drops(raw: Path, pattern: str = "onvm-parent-*-service-1-pid-*.stdout"
                       ) -> tuple[int | None, list[str]]:
    """payload_scan's act_drop from its own stdout (service 1).

    XPM's manager names that file; the adapter launcher writes nf1.log."""
    found, errors = [], []
    for path in sorted(Path(raw).glob(pattern)):
        summary = nf_summary(path.read_text(errors="replace"))
        if summary and summary["service"] == 1:
            found.append(summary)
    if len(found) != 1:
        return None, [f"payload_scan activity summary: expected 1, found {len(found)}"]
    if "payload" not in found[0]["tag"]:
        errors.append(f"service 1 NF tag is {found[0]['tag']!r}, not payload_scan")
    return found[0]["dropped"], errors


def e5_accounting(result: dict, nf_policy_drops: int | None, monitors: list[dict],
                  native_nfs: int) -> dict:
    """Pure accounting over generator result.json, the NF drop count and
    flow_monitor records; returns the figures and a list of errors."""
    errors = []
    if result.get("traffic_mode") != "ipv4-udp":
        errors.append("generator was not in IPv4/UDP mode")
    offered, received = result["offered_packets"], result["received_packets"]
    blocked_offered = result["blocked_offered_packets"]
    blocked_delivered = result["blocked_delivered_packets"]
    offered_all = offered + result["warmup_offered_packets"]
    received_all = received + result["warmup_received_packets"]
    blocked_all = blocked_offered + result["warmup_blocked_offered_packets"]
    blocked_delivered_all = blocked_delivered + result["warmup_blocked_delivered_packets"]
    expected = offered - blocked_offered
    if not 0 <= blocked_offered <= offered or expected <= 0:
        errors.append("inconsistent blocked/offered generator counts")
        expected = max(expected, 0)
    if received > expected:
        errors.append("more deliveries than expected deliveries")
    if blocked_delivered_all:
        errors.append("policy failure: frames of signature flows were delivered")
    if result.get("payload_mismatches", 0):
        errors.append("delivered payload differs from the expected AES-CTR ciphertext")
    unintended = expected - received
    figures = {
        "offered_packets": offered, "expected_packets": expected, "received_packets": received,
        "blocked_offered_packets": blocked_offered, "blocked_delivered_packets": blocked_delivered,
        "intentional_filtered_packets": blocked_offered - blocked_delivered,
        "unintended_loss_packets": unintended,
        "unintended_loss_pct": unintended * 100 / expected if expected else None,
        "intentional_filter_share_pct": blocked_offered * 100 / offered if offered else None,
        "whole_run": {"offered": offered_all, "received": received_all,
                      "blocked_offered": blocked_all, "blocked_delivered": blocked_delivered_all,
                      "generator_missing": offered_all - received_all},
    }
    if nf_policy_drops is None:
        errors.append("payload_scan drop counter unavailable")
    else:
        missing = offered_all - received_all
        figures["whole_run"].update(
            nf_policy_drops=nf_policy_drops,
            unintended_loss_nf_reconciled=missing - nf_policy_drops,
            nf_drops_minus_blocked_frames=nf_policy_drops - (blocked_all - blocked_delivered_all))
    stages = {}
    for record in monitors:
        position = record.get("native_monitor")
        if position not in stages or record.get("packets", 0) >= stages[position].get("packets", 0):
            stages[position] = record
    if set(stages) != set(range(native_nfs)):
        errors.append("flow_monitor records do not cover every native stage")
    for position, record in sorted(stages.items()):
        if record.get("ipv4_l4_packets", -1) < received_all:
            errors.append(f"flow_monitor {position} saw fewer IPv4/UDP frames than were delivered")
        if record.get("flow_packet_sum", -1) + record.get("table_overflow", 0) != record.get("ipv4_l4_packets"):
            errors.append(f"flow_monitor {position} per-flow sum does not reconcile")
    figures["flow_monitor"] = [stages[p] for p in sorted(stages)]
    return {"figures": figures, "errors": sorted(set(errors))}
