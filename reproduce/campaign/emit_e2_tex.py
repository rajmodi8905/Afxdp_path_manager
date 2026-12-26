#!/usr/bin/env python3
"""Render verified E2 comparison rows for the manuscript."""
import argparse
import csv
from pathlib import Path

PROFILES = ("adapter-dedicated", "adapter-fused", "xpm-classifier", "xpm-redirect")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("comparison", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--session", required=True)
    args = parser.parse_args()
    with args.comparison.open() as stream:
        groups = {}
        for row in csv.DictReader(stream):
            if row["session"] == args.session:
                groups.setdefault(int(row["frame_bytes"]), {})[row["system"]] = row
    assert 64 in groups
    for group in groups.values():
        assert set(group) == set(PROFILES) and all(row["valid_confirms"] == row["common_valid"] == "5"
                                                   for row in group.values())
    lines = ["% Generated from the audited E2 comparison.csv."]
    lines.append(r"\newcommand{\adapterCurrentRows}{%")
    for size, group in sorted(groups.items()):
        values = [float(group[k]["pdr_median_mpps"]) for k in PROFILES]
        difference = 100 * (values[-1] / max(values[:2]) - 1)
        lines.append(" & ".join([str(size), *(f"{v:.3f}" for v in values),
                                f"{difference:+.1f}\\%"]) + r" \\")
    lines.append("}")
    names = ("Dedicated", "Fused", "Classifier", "Redirect")
    for profile, name in zip(PROFILES, names):
        row = groups[64][profile]
        for field, suffix, digits in (
            ("pdr_median_mpps", "Pdr", 3), ("common_offered_mpps", "Load", 3),
            ("common_median_p99_us", "Pnine", 1), ("common_median_cycles", "Cycles", 0),
            ("common_median_cache_misses", "Misses", 1), ("common_median_occupied_cores", "Cores", 1)):
            lines.append(r"\newcommand{\adapter" + name + suffix + "}{" + f"{float(row[field]):.{digits}f}" + "}")
    args.output.write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
