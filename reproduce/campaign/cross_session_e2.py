#!/usr/bin/env python3
"""Combine independent E2 sessions: medians, hierarchical bootstrap CIs, and TOST.

Input is the `paired-observations.csv` that `summarize_e2.py` writes when it is
given every session (`--session A --session B ...`). Only the confirmation
phase is used: five 30-second delivered rates per system and session, taken
at that session's own confirmed PDR.

For each frame size and contrast (XPM redirect vs a reference system):

* per-session median delivered rate of each system and their ratio;
* the median of the per-session ratios;
* a 95% hierarchical bootstrap interval for the ratio of medians
  (resample sessions, then the confirmations inside each session);
* a two one-sided t-test (TOST) on the session-level log ratios against an
  equivalence margin of +/- MARGIN_PCT. With n sessions the test has n-1
  degrees of freedom, so three sessions give little power: a failure to show
  equivalence is not evidence of a difference.
"""
import argparse
from collections import defaultdict
import csv
import json
import math
import random
from pathlib import Path
from statistics import mean, median, stdev

# One-sided 95% Student t quantiles, df 1..10.
T95 = {1: 6.314, 2: 2.920, 3: 2.353, 4: 2.132, 5: 2.015, 6: 1.943, 7: 1.895, 8: 1.860, 9: 1.833, 10: 1.812}


def load(path):
    groups = defaultdict(lambda: defaultdict(lambda: {"xpm": [], "ref": []}))
    with path.open(newline="") as stream:
        for row in csv.DictReader(stream):
            if row["phase"] != "confirmation" or row["metric"] != "rx_mpps":
                continue
            if "NA" in (row["xpm_redirect"], row["reference"]):
                continue
            key = (int(row["frame_bytes"]), row["contrast"])
            cell = groups[key][row["session"]]
            cell["xpm"].append(float(row["xpm_redirect"]))
            cell["ref"].append(float(row["reference"]))
    return groups


def ratio_of_medians(sessions):
    return median(median(s["xpm"]) for s in sessions) / median(median(s["ref"]) for s in sessions)


def bootstrap(sessions, draws, rng):
    values = []
    for _ in range(draws):
        picked = [rng.choice(sessions) for _ in sessions]
        resampled = [{"xpm": [rng.choice(s["xpm"]) for _ in s["xpm"]],
                      "ref": [rng.choice(s["ref"]) for _ in s["ref"]]} for s in picked]
        values.append(ratio_of_medians(resampled))
    values.sort()
    return values[int(.025 * draws)], values[int(.975 * draws) - 1]


def tost(log_ratios, margin_pct):
    n = len(log_ratios)
    if n < 2:
        return None
    bound = math.log(1 + margin_pct / 100)
    m, s = mean(log_ratios), stdev(log_ratios)
    if s == 0:
        return {"n": n, "equivalent": abs(m) < bound, "p_lower": 0.0 if m > -bound else 1.0,
                "p_upper": 0.0 if m < bound else 1.0, "note": "zero between-session variance"}
    se = s / math.sqrt(n)
    t_lower, t_upper = (m + bound) / se, (bound - m) / se
    critical = T95.get(n - 1, 1.645)
    return {"n": n, "mean_log_ratio": m, "se": se, "t_lower": t_lower, "t_upper": t_upper,
            "t_critical": critical, "equivalent": min(t_lower, t_upper) > critical}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--paired", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--margin-pct", type=float, default=5.0)
    parser.add_argument("--draws", type=int, default=10000)
    parser.add_argument("--seed", type=int, default=20261222)
    args = parser.parse_args()
    rng = random.Random(args.seed)
    rows = []
    for (size, contrast), by_session in sorted(load(args.paired).items()):
        sessions = [by_session[name] for name in sorted(by_session)]
        per_session = {name: median(c["xpm"]) / median(c["ref"]) for name, c in sorted(by_session.items())}
        low, high = bootstrap(sessions, args.draws, rng) if len(sessions) > 1 else (None, None)
        test = tost([math.log(v) for v in per_session.values()], args.margin_pct)
        if test is None or low is None:
            verdict = "single session"
        elif test["equivalent"]:
            verdict = "equivalent"
        elif low > 1:
            verdict = "higher"
        elif high < 1:
            verdict = "lower"
        else:
            verdict = "inconclusive"
        rows.append({
            "frame_bytes": size, "contrast": contrast, "sessions": len(sessions),
            "xpm_median_mpps": median(median(s["xpm"]) for s in sessions),
            "reference_median_mpps": median(median(s["ref"]) for s in sessions),
            "median_session_ratio": median(per_session.values()),
            "per_session_ratio": json.dumps({k: round(v, 4) for k, v in per_session.items()}),
            "ratio_ci95_low": low, "ratio_ci95_high": high,
            "tost_margin_pct": args.margin_pct, "verdict": verdict,
            "tost_equivalent": None if test is None else test["equivalent"],
            "tost_detail": None if test is None else json.dumps({k: (round(v, 5) if isinstance(v, float) else v)
                                                                   for k, v in test.items()}),
        })
    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / "cross-session.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]) if rows else ["frame_bytes"])
        writer.writeheader()
        writer.writerows({k: "NA" if v is None else v for k, v in row.items()} for row in rows)
    lines = ["# E2 across independent sessions", "",
             f"Equivalence margin: +/-{args.margin_pct:g}% on the delivered-rate ratio (XPM redirect / reference).",
             "Interval: 95% hierarchical bootstrap over sessions, then confirmations within sessions.", "",
             "| Frame (B) | Contrast | Sessions | Median session ratio | 95% CI | Verdict |",
             "|---:|---|---:|---:|---|---|"]
    for row in rows:
        ci = "NA" if row["ratio_ci95_low"] is None else f"{row['ratio_ci95_low']:.3f}-{row['ratio_ci95_high']:.3f}"
        lines.append(f"| {row['frame_bytes']} | {row['contrast']} | {row['sessions']} | "
                     f"{row['median_session_ratio']:.3f} | {ci} | {row['verdict']} |")
    lines += ["", "Verdicts: *equivalent* if the TOST shows the ratio within the margin; otherwise *higher* or "
              "*lower* if the interval excludes 1, else *inconclusive*. With few sessions an inconclusive result "
              "is expected even for equal systems and is not evidence that they differ. Bootstrap intervals over "
              "three sessions understate between-session uncertainty."]
    (args.output / "cross-session.md").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
