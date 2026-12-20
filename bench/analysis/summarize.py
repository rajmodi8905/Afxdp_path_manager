#!/usr/bin/env python3
"""Compute deterministic medians and spread from validated raw repetitions."""

from __future__ import annotations

import argparse
import csv
import statistics
from pathlib import Path
from typing import Iterable

try:
    from .validate import METRICS, Sample, load_and_validate
except ImportError:
    from validate import METRICS, Sample, load_and_validate

FIELDS = (
    "variant", "frame_size", "metric", "repetitions", "median",
    "minimum", "q1", "q3", "maximum",
)


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def summarize_samples(samples: Iterable[Sample], metrics: Iterable[str] = METRICS,
                      variants: set[str] | None = None) -> list[dict[str, object]]:
    selected = tuple(metrics)
    unknown = set(selected) - set(METRICS)
    if unknown:
        raise ValueError(f"unknown metrics: {', '.join(sorted(unknown))}")
    groups: dict[tuple[str, int, str], list[float]] = {}
    for sample in samples:
        if variants is not None and sample.variant not in variants:
            continue
        for metric in selected:
            groups.setdefault((sample.variant, sample.frame_size, metric), []).append(
                sample.metrics[metric]
            )
    rows: list[dict[str, object]] = []
    for (variant, frame_size, metric), values in sorted(groups.items()):
        rows.append({
            "variant": variant, "frame_size": frame_size, "metric": metric,
            "repetitions": len(values), "median": statistics.median(values),
            "minimum": min(values), "q1": percentile(values, 0.25),
            "q3": percentile(values, 0.75), "maximum": max(values),
        })
    return rows


def display(value: object) -> object:
    return format(value, ".12g") if isinstance(value, float) else value


def write_summary(path: Path, rows: Iterable[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows({field: display(row[field]) for field in FIELDS} for row in rows)


def run(inputs: list[Path], output: Path, min_repetitions: int,
        metrics: Iterable[str] = METRICS, variants: set[str] | None = None) -> None:
    validated = load_and_validate(inputs, min_repetitions)
    rows = summarize_samples(validated.samples, metrics, variants)
    if not rows:
        raise ValueError("no matching result points")
    write_summary(output, rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--min-repetitions", type=int, default=5)
    args = parser.parse_args()
    run(args.input, args.output, args.min_repetitions)
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
