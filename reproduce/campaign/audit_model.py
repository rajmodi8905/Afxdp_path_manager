#!/usr/bin/env python3
"""Separate H1's absolute bound from its registered relative prediction."""
import argparse
import csv
import json
import math
from pathlib import Path
from statistics import median

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--archive", type=Path, required=True)
parser.add_argument("--article", type=Path, required=True)
parser.add_argument("--out", type=Path, required=True)
args = parser.parse_args()
predict = json.loads((args.article / "analysis/predictions/e3-t1-prediction.json").read_text())["hypotheses"]
result = {}
for work in (0, 100, 200, 300, 400):
    folder = args.archive / f"e3-spin-{work}"
    state = json.loads((folder / "campaign-status.json").read_text())
    case = next(iter(state["cases"].values()))["pdr"]
    points = [json.loads((folder / run / "point.json").read_text()) for run in case["records"]]
    result[work] = (case["rate_pps"] / 1e6, median(p["rx_mpps"] for p in points))

rows = []
for index, (name, hypothesis) in enumerate(predict.items(), 1):
    for work, (target, delivered) in result.items():
        model = min(hypothesis["x_others_mpps"], 1000 / (hypothesis["d_nf_ns"] + work))
        if index == 1:
            reported = result[0][0] * hypothesis["pdr_mpps_relative_to_pdr0"][str(work)]
        else:
            reported = hypothesis["pdr_mpps"][str(work)]
            if not math.isclose(model, reported, abs_tol=0.002):
                raise ValueError(f"{name} at {work}: reconstructed {model} vs registered {reported}")
        rows.append(dict(hypothesis=name, spin_ns=work, target_offered_mpps=target,
                         measured_delivered_mpps=delivered, absolute_model_mpps=model,
                         registered_prediction_mpps=reported,
                         target_relative_to_prediction_pct=100 * (target / reported - 1),
                         delivered_relative_to_prediction_pct=100 * (delivered / reported - 1),
                         prediction_relative_to_target_pct=100 * (reported / target - 1)))

with args.out.open("w", newline="") as f:
    writer = csv.DictWriter(f, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
for index, name in enumerate(predict, 1):
    group = [r for r in rows if r["hypothesis"] == name and r["spin_ns"]]
    target = max(abs(r["target_relative_to_prediction_pct"]) for r in group)
    delivered = max(abs(r["delivered_relative_to_prediction_pct"]) for r in group)
    print(f"H{index}: maximum errors target={target:.4f}%, delivered={delivered:.4f}%")
