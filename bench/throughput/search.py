#!/usr/bin/env python3
"""Automatically locate sustainable and zero-loss throughput knees."""

from __future__ import annotations

import argparse
import csv
import json
import math
import subprocess
import sys
from pathlib import Path
from typing import Any

DEFAULT_FRAMES = (64, 128, 256, 512, 1024, 1518)
DEFAULT_COARSE = (10.0, 25.0, 50.0, 75.0, 90.0, 100.0)
POINT_FIELDS = (
    "frame_size", "requested_load_percent", "repetition", "duration_seconds",
    "offered_packets", "received_packets", "offered_pps", "rx_pps",
    "offered_mpps", "rx_mpps", "offered_wire_gbps", "rx_wire_gbps",
    "actual_load_percent", "generator_error_pct_points", "loss_pct",
    "correctness_pass", "generator_pass", "sustainable", "zero_loss",
    "point_directory",
)


def parse_numbers(value: str, *, integer: bool = False) -> list[float] | list[int]:
    try:
        values = [int(item) if integer else float(item)
                  for item in value.split(",")]
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"invalid comma-separated values: {value}") from error
    if not values:
        raise argparse.ArgumentTypeError("at least one value is required")
    return values


def load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path}: expected a JSON object")
    return value


def finite_number(value: Any, label: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{label} must be numeric") from error
    if not math.isfinite(result):
        raise ValueError(f"{label} must be finite")
    return result


def point_name(frame_size: int, load: float, repetition: int) -> str:
    scaled = round(load * 1000)
    return f"frame-{frame_size}/load-{scaled:06d}/run-{repetition:02d}"


def evaluate_point(
    raw: dict[str, Any], frame_size: int, requested_load: float,
    repetition: int, link_mbps: float, loss_threshold: float,
    generator_tolerance: float, directory: Path,
) -> dict[str, Any]:
    if int(raw.get("schema_version", 0)) != 1:
        raise ValueError("point schema_version must be 1")
    if int(raw.get("frame_size", 0)) != frame_size:
        raise ValueError("point frame_size does not match request")
    reported_load = finite_number(
        raw.get("requested_load_percent"), "requested_load_percent"
    )
    if not math.isclose(reported_load, requested_load, abs_tol=1e-9):
        raise ValueError("point requested load does not match request")
    duration = finite_number(raw.get("duration_seconds"), "duration_seconds")
    offered = finite_number(raw.get("offered_packets"), "offered_packets")
    received = finite_number(raw.get("received_packets"), "received_packets")
    if duration <= 0 or offered < 0 or received < 0 or received > offered:
        raise ValueError("point duration/count relationship is invalid")
    if not isinstance(raw.get("correctness_pass"), bool):
        raise ValueError("point correctness_pass must be boolean")

    wire_bits = (frame_size + 20) * 8
    line_pps = link_mbps * 1_000_000 / wire_bits
    offered_pps = offered / duration
    rx_pps = received / duration
    actual_load = offered_pps * 100 / line_pps
    generator_error = abs(actual_load - requested_load)
    loss_pct = ((offered - received) * 100 / offered) if offered else 100.0
    generator_pass = generator_error <= generator_tolerance and raw.get("generator_rate_pass", True) is True
    correctness = raw["correctness_pass"]
    sustainable = correctness and generator_pass and loss_pct <= loss_threshold
    zero_loss = sustainable and received == offered
    return {
        "frame_size": frame_size,
        "requested_load_percent": requested_load,
        "repetition": repetition,
        "duration_seconds": duration,
        "offered_packets": offered,
        "received_packets": received,
        "offered_pps": offered_pps,
        "rx_pps": rx_pps,
        "offered_mpps": offered_pps / 1_000_000,
        "rx_mpps": rx_pps / 1_000_000,
        "offered_wire_gbps": offered_pps * wire_bits / 1_000_000_000,
        "rx_wire_gbps": rx_pps * wire_bits / 1_000_000_000,
        "actual_load_percent": actual_load,
        "generator_error_pct_points": generator_error,
        "loss_pct": loss_pct,
        "correctness_pass": correctness,
        "generator_pass": generator_pass,
        "sustainable": sustainable,
        "zero_loss": zero_loss,
        "point_directory": str(directory),
    }


def run_point(
    runner: Path, output: Path, frame_size: int, load: float, repetition: int,
    duration: int, link_mbps: float, loss_threshold: float,
    generator_tolerance: float, resume: bool,
) -> dict[str, Any]:
    relative = Path(point_name(frame_size, load, repetition))
    directory = output / "points" / relative
    result_path = directory / "point.json"
    directory.mkdir(parents=True, exist_ok=True)
    if not (resume and result_path.is_file()):
        command = [
            str(runner), "--frame-size", str(frame_size),
            "--load-percent", format(load, ".6f"),
            "--duration", str(duration), "--output", str(directory),
            "--repetition", str(repetition),
        ]
        completed = subprocess.run(command, check=False, text=True,
                                   capture_output=True)
        (directory / "runner.stdout").write_text(
            completed.stdout, encoding="utf-8"
        )
        (directory / "runner.stderr").write_text(
            completed.stderr, encoding="utf-8"
        )
        if completed.returncode != 0:
            raise RuntimeError(
                f"point runner failed for frame={frame_size} load={load:g}% "
                f"run={repetition}: exit {completed.returncode}"
            )
    if not result_path.is_file():
        raise RuntimeError(f"point runner did not create {result_path}")
    return evaluate_point(
        load_json(result_path), frame_size, load, repetition, link_mbps,
        loss_threshold, generator_tolerance, directory,
    )


def load_passes(points: list[dict[str, Any]]) -> bool:
    return bool(points) and all(bool(point["sustainable"]) for point in points)


def load_zero_loss(points: list[dict[str, Any]]) -> bool:
    return bool(points) and all(bool(point["zero_loss"]) for point in points)


def refine_loads(coarse: list[float], by_load: dict[float, list[dict[str, Any]]],
                 step: float) -> list[float]:
    passing = [load for load in coarse if load_passes(by_load[load])]
    lower = max(passing, default=0.0)
    if lower >= 100.0:
        return []
    failures_above = [load for load in coarse
                      if load > lower and not load_passes(by_load[load])]
    upper = min(failures_above, default=100.0)
    candidates: list[float] = []
    current = lower + step
    while current < upper - 1e-9:
        rounded = round(current, 6)
        if rounded not in by_load:
            candidates.append(rounded)
        current += step
    return candidates


def summarize_frame(frame_size: int, by_load: dict[float, list[dict[str, Any]]],
                    link_mbps: float, loss_threshold: float) -> dict[str, Any]:
    all_points = [point for points in by_load.values() for point in points]
    reportable = [point for point in all_points
                  if point["correctness_pass"] and point["generator_pass"]]
    sustainable_loads = [load for load, points in by_load.items()
                         if load_passes(points)]
    zero_loss_loads = [load for load, points in by_load.items()
                       if load_zero_loss(points)]

    def load_summary(load: float | None) -> dict[str, Any] | None:
        if load is None:
            return None
        points = by_load[load]
        mean_rx_pps = sum(float(point["rx_pps"]) for point in points) / len(points)
        wire_bits = (frame_size + 20) * 8
        return {
            "requested_load_percent": load,
            "mean_rx_mpps": mean_rx_pps / 1_000_000,
            "mean_rx_wire_gbps": mean_rx_pps * wire_bits / 1_000_000_000,
            "worst_loss_pct": max(float(point["loss_pct"]) for point in points),
            "repetitions": len(points),
        }

    maximum = max(reportable, key=lambda point: float(point["rx_pps"]),
                  default=None)
    return {
        "frame_size": frame_size,
        "wire_bits_per_packet": (frame_size + 20) * 8,
        "line_rate_mbps": link_mbps,
        "loss_threshold_pct": loss_threshold,
        "measured_load_percent": sorted(by_load),
        "maximum_observed": (
            {
                "requested_load_percent": maximum["requested_load_percent"],
                "rx_mpps": maximum["rx_mpps"],
                "rx_wire_gbps": maximum["rx_wire_gbps"],
                "loss_pct": maximum["loss_pct"],
            } if maximum else None
        ),
        "highest_sustainable": load_summary(
            max(sustainable_loads) if sustainable_loads else None
        ),
        "highest_zero_loss": load_summary(
            max(zero_loss_loads) if zero_loss_loads else None
        ),
        "saturation_knee_located": bool(sustainable_loads) and (
            max(sustainable_loads) == 100.0
            or any(load > max(sustainable_loads) and
                   any(point["generator_pass"] and point["correctness_pass"] and
                       point["loss_pct"] > loss_threshold for point in points)
                   for load, points in by_load.items())
        ),
    }


def write_points(path: Path, points: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=POINT_FIELDS)
        writer.writeheader()
        for point in sorted(points, key=lambda item: (
                int(item["frame_size"]), float(item["requested_load_percent"]),
                int(item["repetition"]))):
            writer.writerow(point)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--point-runner", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--frame-sizes", default=",".join(map(str, DEFAULT_FRAMES)))
    parser.add_argument("--coarse-loads", default=",".join(map(str, DEFAULT_COARSE)))
    parser.add_argument("--refine-step", type=float, default=1.0)
    parser.add_argument("--loss-threshold-pct", type=float, default=0.01)
    parser.add_argument("--generator-tolerance-pct-points", type=float, default=1.0)
    parser.add_argument("--link-mbps", type=float, default=100000.0)
    parser.add_argument("--duration", type=int, default=30)
    parser.add_argument("--repetitions", type=int, default=5)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()

    frames = [int(value) for value in parse_numbers(args.frame_sizes, integer=True)]
    coarse = [float(value) for value in parse_numbers(args.coarse_loads)]
    if any(size < 64 or size > 1518 for size in frames):
        parser.error("frame sizes must be 64..1518 including FCS")
    if sorted(set(coarse)) != coarse or any(load <= 0 or load > 100 for load in coarse):
        parser.error("coarse loads must be unique, increasing, and within (0, 100]")
    if args.refine_step <= 0 or args.refine_step > 2:
        parser.error("refine-step must be within (0, 2]")
    if args.loss_threshold_pct < 0 or args.generator_tolerance_pct_points < 0:
        parser.error("thresholds must be non-negative")
    if args.link_mbps <= 0 or args.duration <= 0 or args.repetitions <= 0:
        parser.error("link-mbps, duration, and repetitions must be positive")
    runner = args.point_runner.resolve()
    if not runner.is_file() or not runner.stat().st_mode & 0o111:
        parser.error("point-runner must be an executable file")

    args.output.mkdir(parents=True, exist_ok=True)
    all_points: list[dict[str, Any]] = []
    summaries: list[dict[str, Any]] = []
    for frame_size in frames:
        by_load: dict[float, list[dict[str, Any]]] = {}
        for load in coarse:
            by_load[load] = [
                run_point(runner, args.output, frame_size, load, repetition,
                          args.duration, args.link_mbps,
                          args.loss_threshold_pct,
                          args.generator_tolerance_pct_points, args.resume)
                for repetition in range(1, args.repetitions + 1)
            ]
        for load in refine_loads(coarse, by_load, args.refine_step):
            by_load[load] = [
                run_point(runner, args.output, frame_size, load, repetition,
                          args.duration, args.link_mbps,
                          args.loss_threshold_pct,
                          args.generator_tolerance_pct_points, args.resume)
                for repetition in range(1, args.repetitions + 1)
            ]
        all_points.extend(point for points in by_load.values() for point in points)
        summaries.append(summarize_frame(
            frame_size, by_load, args.link_mbps, args.loss_threshold_pct
        ))

    result = {
        "schema_version": 1,
        "method": "coarse sweep followed by automatic pass/fail bracket refinement",
        "coarse_load_percent": coarse,
        "refine_step_percent": args.refine_step,
        "loss_threshold_pct": args.loss_threshold_pct,
        "generator_tolerance_pct_points": args.generator_tolerance_pct_points,
        "duration_seconds": args.duration,
        "repetitions": args.repetitions,
        "frames": summaries,
        "passed": all(summary["saturation_knee_located"] for summary in summaries),
    }
    write_points(args.output / "throughput-points.csv", all_points)
    (args.output / "throughput-summary.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(args.output / "throughput-summary.json")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
