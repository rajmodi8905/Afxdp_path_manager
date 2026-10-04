#!/usr/bin/env python3
"""Collect validated closed-loop latency distributions under offered load."""

from __future__ import annotations

import argparse
import csv
import json
import math
import subprocess
from pathlib import Path
from typing import Any

DEFAULT_FRACTIONS = (0.0, 0.5, 0.9, 0.99)
ERROR_FIELDS = (
    "wrong_magic", "wrong_path_id", "wrong_hop_count", "duplicates",
    "out_of_order_packets", "missing_sequence_numbers", "malformed_packets",
)


def load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path}: expected a JSON object")
    return value


def percentile(values: list[float], fraction: float) -> float:
    position = (len(values) - 1) * fraction
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return values[lower]
    return values[lower] + (values[upper] - values[lower]) * (position - lower)


def read_samples(path: Path) -> list[float]:
    values: list[float] = []
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        try:
            value = float(raw)
        except ValueError as error:
            raise ValueError(f"{path}:{number}: non-numeric sample") from error
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"{path}:{number}: invalid latency sample")
        values.append(value)
    if not values:
        raise ValueError(f"{path}: no latency samples")
    values.sort()
    return values


def validate_artifacts(directory: Path, frame_size: int, target_pps: float,
                       tolerance_pct: float) -> dict[str, Any]:
    load = load_json(directory / "load.json")
    validation = load_json(directory / "validation.json")
    samples = read_samples(directory / "latency-us.txt")
    if int(load.get("schema_version", 0)) != 1:
        raise ValueError("load schema_version must be 1")
    if int(load.get("frame_size", 0)) != frame_size:
        raise ValueError("load frame_size does not match request")
    actual_pps = float(load.get("actual_offered_pps", -1))
    reported_target = float(load.get("target_offered_pps", -1))
    if not math.isfinite(actual_pps) or actual_pps < 0:
        raise ValueError("actual_offered_pps is invalid")
    if not math.isclose(reported_target, target_pps, rel_tol=1e-9, abs_tol=1e-6):
        raise ValueError("load target does not match request")
    denominator = max(target_pps, 1.0)
    rate_error_pct = abs(actual_pps - target_pps) * 100 / denominator
    if rate_error_pct > tolerance_pct:
        raise ValueError("offered load is outside generator tolerance")
    if validation.get("passed") is not True:
        raise ValueError("sequence/path/hop validation did not pass")
    if any(int(validation.get(field, -1)) != 0 for field in ERROR_FIELDS):
        raise ValueError("validation contains a non-zero anomaly counter")
    if int(validation.get("valid_packets", -1)) != len(samples):
        raise ValueError("latency sample and valid packet counts differ")
    return {
        "actual_offered_pps": actual_pps,
        "rate_error_pct": rate_error_pct,
        "samples": samples,
        "expected_path_id": validation.get("expected_path_id"),
        "expected_hop_count": validation.get("expected_hop_count"),
    }


def load_name(fraction: float) -> str:
    return "low-rate" if fraction == 0 else f"{fraction * 100:g}pct-sustainable"


def run_point(runner: Path, output: Path, frame_size: int, fraction: float,
              target_pps: float, duration: int, repetition: int,
              tolerance_pct: float, resume: bool) -> dict[str, Any]:
    directory = (output / "points" / f"frame-{frame_size}" /
                 load_name(fraction) / f"run-{repetition:02d}")
    directory.mkdir(parents=True, exist_ok=True)
    required = ("load.json", "validation.json", "latency-us.txt")
    if not (resume and all((directory / name).is_file() for name in required)):
        command = [
            str(runner), "--frame-size", str(frame_size),
            "--offered-pps", format(target_pps, ".6f"),
            "--duration", str(duration), "--output", str(directory),
            "--repetition", str(repetition), "--load-label", load_name(fraction),
        ]
        completed = subprocess.run(command, check=False, capture_output=True, text=True)
        (directory / "runner.stdout").write_text(completed.stdout, encoding="utf-8")
        (directory / "runner.stderr").write_text(completed.stderr, encoding="utf-8")
        if completed.returncode != 0:
            raise RuntimeError(
                f"latency runner failed for frame={frame_size} "
                f"load={load_name(fraction)} run={repetition}: "
                f"exit {completed.returncode}"
            )
    artifacts = validate_artifacts(directory, frame_size, target_pps, tolerance_pct)
    samples = artifacts.pop("samples")
    return {
        "frame_size": frame_size,
        "load_label": load_name(fraction),
        "sustainable_fraction": fraction,
        "target_offered_pps": target_pps,
        "repetition": repetition,
        "latency_samples": len(samples),
        "latency_p50_us": percentile(samples, 0.50),
        "latency_p95_us": percentile(samples, 0.95),
        "latency_p99_us": percentile(samples, 0.99),
        "latency_p999_us": percentile(samples, 0.999),
        "point_directory": str(directory),
        **artifacts,
        "_samples": samples,
    }


def throughput_by_frame(summary: dict[str, Any]) -> dict[int, float]:
    result: dict[int, float] = {}
    for frame in summary.get("frames", []):
        sustainable = frame.get("highest_sustainable") or {}
        mpps = sustainable.get("mean_rx_mpps")
        if mpps is not None and float(mpps) > 0:
            result[int(frame["frame_size"])] = float(mpps) * 1_000_000
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--throughput-summary", type=Path, required=True)
    parser.add_argument("--point-runner", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--fractions", default="0,0.5,0.9,0.99")
    parser.add_argument("--low-rate-pps", type=float, default=1000.0)
    parser.add_argument("--duration", type=int, default=30)
    parser.add_argument("--repetitions", type=int, default=5)
    parser.add_argument("--generator-tolerance-pct", type=float, default=1.0)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    try:
        fractions = [float(value) for value in args.fractions.split(",")]
    except ValueError:
        parser.error("fractions must be comma-separated numbers")
    if fractions != list(DEFAULT_FRACTIONS):
        parser.error("fractions must be exactly 0,0.5,0.9,0.99")
    if args.low_rate_pps <= 0 or args.duration <= 0 or args.repetitions <= 0:
        parser.error("rates, duration, and repetitions must be positive")
    if args.generator_tolerance_pct < 0:
        parser.error("generator tolerance must be non-negative")
    runner = args.point_runner.resolve()
    if not runner.is_file() or not runner.stat().st_mode & 0o111:
        parser.error("point-runner must be executable")
    knees = throughput_by_frame(load_json(args.throughput_summary))
    if not knees:
        parser.error("throughput summary has no sustainable frame-size knee")

    args.output.mkdir(parents=True, exist_ok=True)
    points: list[dict[str, Any]] = []
    groups: list[dict[str, Any]] = []
    for frame_size, sustainable_pps in sorted(knees.items()):
        for fraction in fractions:
            target = args.low_rate_pps if fraction == 0 else sustainable_pps * fraction
            group_points = [
                run_point(runner, args.output, frame_size, fraction, target,
                          args.duration, repetition,
                          args.generator_tolerance_pct, args.resume)
                for repetition in range(1, args.repetitions + 1)
            ]
            combined = sorted(
                sample for point in group_points for sample in point["_samples"]
            )
            groups.append({
                "frame_size": frame_size,
                "load_label": load_name(fraction),
                "sustainable_fraction": fraction,
                "target_offered_pps": target,
                "latency_samples": len(combined),
                "latency_p50_us": percentile(combined, 0.50),
                "latency_p95_us": percentile(combined, 0.95),
                "latency_p99_us": percentile(combined, 0.99),
                "latency_p999_us": percentile(combined, 0.999),
                "validation_pass": True,
            })
            points.extend(group_points)

    fieldnames = [key for key in points[0] if key != "_samples"]
    with (args.output / "latency-points.csv").open(
            "w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows({key: value for key, value in point.items()
                          if key != "_samples"} for point in points)
    result = {
        "schema_version": 1,
        "measurement": "end-to-end closed-loop latency under load",
        "load_fractions": fractions,
        "groups": groups,
        "passed": len(groups) == len(knees) * len(fractions),
    }
    (args.output / "latency-summary.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(args.output / "latency-summary.json")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
