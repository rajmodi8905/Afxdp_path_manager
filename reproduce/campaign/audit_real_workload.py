#!/usr/bin/env python3
"""Audit the completed real-workload campaigns and locate stage backpressure."""
import argparse
import csv
import hashlib
import json
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--archive", type=Path, required=True)
parser.add_argument("--output", type=Path, required=True)
args = parser.parse_args()
rows = []
for name in ("e5", "e5-1518"):
    root = args.archive / name
    state = json.loads((root / "campaign-status.json").read_text())
    case = next(iter(state["cases"].values()))["pdr"]
    for record in state["points"]:
        if record["classification"] != "valid" or record["returncode"]:
            continue
        relative = record["relative"]
        directory = root / relative
        evidence = (directory / record["evidence_file"]).read_bytes()
        if hashlib.sha256(evidence).hexdigest() != record["evidence_sha256"]:
            raise ValueError(f"Invalid evidence digest in {directory}")
        point = json.loads(evidence)
        if not (point["correctness_pass"] and point["cleanup_verified"] and point["generator_rate_pass"]):
            raise ValueError(f"Point audit failed in {directory}")
        payload = (directory / "raw/manager.log").read_bytes()
        log = payload.decode(errors="replace")
        roles = (("ONVM service 1 NF binary override:", "payload_scan"),
                 ("ONVM service 2 NF binary override:", "aes_encrypt"))
        for required in roles:
            if not any(all(token in line for token in required) for line in log.splitlines()):
                raise ValueError(f"NF role readback missing in {directory}")
        services = {1: [], 2: []}
        for line in log.splitlines():
            if not line.startswith('{"onvm_nf":'):
                continue
            stats = json.loads(line)
            services[stats["service"]].append(stats)
        scanner, aes = services[1], services[2]
        if not scanner or not aes:
            raise ValueError(f"NF stats missing in {directory}")
        rows.append(dict(campaign=name, run_id=relative, frame_bytes=point["frame_size"],
                         pdr_confirmation=relative in case["records"], offered_pps=point["offered_mpps"] * 1e6,
                         delivered_pps=point["rx_mpps"] * 1e6, unexpected_loss_pct=point["loss_pct"],
                         scanner_tx_drop=scanner[-1]["tx_drops"], aes_rx_drop=aes[-1]["rx_drops"],
                         aes_tx_drop=aes[-1]["tx_drops"], aes_rx_ring_max=max(e["rx_ring_depth"] for e in aes),
                         aes_tx_ring_max=max(e["tx_ring_depth"] for e in aes),
                         manager_log_sha256=hashlib.sha256(payload).hexdigest()))
with args.output.open("w", newline="") as stream:
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
for size in (64, 1518):
    confirmed = [r for r in rows if r["frame_bytes"] == size and r["pdr_confirmation"]]
    print(size, "B confirmed runs", len(confirmed), "largest AES RX ring",
          max(r["aes_rx_ring_max"] for r in confirmed))
plateau = [r for r in rows if r["frame_bytes"] == 1518 and "-survey-" in r["run_id"]
           and r["offered_pps"] > 30_000]
print("1518 B overload surveys:", len(plateau), "range", min(r["delivered_pps"] for r in plateau),
      max(r["delivered_pps"] for r in plateau))
