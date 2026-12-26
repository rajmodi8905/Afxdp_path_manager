#!/usr/bin/env python3
"""Validate normalized benchmark repetitions before paper analysis."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

METRICS = (
    "rx_gbps",
    "latency_p50_us",
    "latency_p99_us",
    "cycles_per_packet",
    "cache_misses_per_packet",
    "context_switches_per_million_packets",
)
ANOMALIES = (
    "wrong_magic",
    "wrong_path_id",
    "wrong_hop_count",
    "duplicates",
    "out_of_order_packets",
    "missing_sequence_numbers",
    "malformed_packets",
)
REQUIRED = {
    "schema_version", "benchmark", "variant", "frame_size", "run",
    "correctness_pass", "loss_pct", "received_packets", "valid_packets",
    *METRICS, *ANOMALIES,
}


@dataclass(frozen=True)
class Sample:
    benchmark: str
    variant: str
    frame_size: int
    repetition: int
    metrics: dict[str, float]
    source: str


@dataclass(frozen=True)
class ValidatedResults:
    samples: tuple[Sample, ...]
    build_mode: str
    source_sha256: dict[str, str]


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def discover_csv(inputs: Iterable[Path]) -> list[Path]:
    discovered: list[Path] = []
    for supplied in inputs:
        path = supplied.resolve()
        if path.is_file():
            discovered.append(path)
            continue
        if not path.is_dir():
            raise ValueError(f"input does not exist: {path}")
        summary = path / "summary.csv"
        candidates = [summary] if summary.is_file() else sorted(path.rglob("*.csv"))
        for candidate in candidates:
            with candidate.open(encoding="utf-8", newline="") as stream:
                header = set(next(csv.reader(stream), []))
            if REQUIRED <= header:
                discovered.append(candidate)
    unique = sorted(set(discovered))
    if not unique:
        raise ValueError("no normalized result CSV files found")
    return unique


def source_build_modes(csv_path: Path) -> set[str]:
    metadata_path = csv_path.parent / "metadata.json"
    metadata_files = [metadata_path] if metadata_path.is_file() else []
    if metadata_files:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        mode = metadata.get("build_mode")
        if isinstance(mode, str):
            return {mode}
    # A master result stores release metadata inside each child result.
    metadata_files = sorted((csv_path.parent / "raw/runs").glob("**/metadata.json"))
    modes: set[str] = set()
    for child in metadata_files:
        value = json.loads(child.read_text(encoding="utf-8")).get("build_mode")
        if isinstance(value, str):
            modes.add(value)
    if not modes:
        raise ValueError(f"{csv_path}: no build_mode metadata")
    return modes


def finite_nonnegative(row: dict[str, str], field: str, location: str) -> float:
    try:
        value = float(row[field])
    except (KeyError, ValueError) as error:
        raise ValueError(f"{location}: {field} is not numeric") from error
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{location}: {field} must be finite and non-negative")
    return value


def load_and_validate(inputs: Iterable[Path], min_repetitions: int = 5,
                      loss_threshold_pct: float = 0.01) -> ValidatedResults:
    if min_repetitions < 1:
        raise ValueError("minimum repetitions must be positive")
    if not math.isfinite(loss_threshold_pct) or loss_threshold_pct < 0:
        raise ValueError("loss threshold must be finite and non-negative")
    csv_paths = discover_csv(inputs)
    samples: list[Sample] = []
    build_modes: set[str] = set()
    hashes: dict[str, str] = {}
    point_sources: dict[tuple[str, int], set[str]] = {}
    for csv_path in csv_paths:
        build_modes.update(source_build_modes(csv_path))
        hashes[str(csv_path)] = file_sha256(csv_path)
        seen_in_file: set[tuple[str, int, int]] = set()
        with csv_path.open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            missing = REQUIRED - set(reader.fieldnames or ())
            if missing:
                raise ValueError(f"{csv_path}: missing columns: {', '.join(sorted(missing))}")
            for line_number, row in enumerate(reader, start=2):
                location = f"{csv_path}:{line_number}"
                if row["schema_version"] != "1":
                    raise ValueError(f"{location}: unsupported schema version")
                if not row["benchmark"] or not row["variant"]:
                    raise ValueError(f"{location}: benchmark and variant are required")
                try:
                    frame_size = int(row["frame_size"])
                    repetition = int(row.get("master_repetition") or row["run"])
                except ValueError as error:
                    raise ValueError(f"{location}: invalid frame size or repetition") from error
                if not 64 <= frame_size <= 1518 or repetition < 1:
                    raise ValueError(f"{location}: frame size or repetition out of range")
                if row["correctness_pass"].lower() != "true":
                    raise ValueError(f"{location}: correctness did not pass")
                loss_pct = finite_nonnegative(row, "loss_pct", location)
                if loss_pct > loss_threshold_pct:
                    raise ValueError(
                        f"{location}: loss {loss_pct}% exceeds {loss_threshold_pct}%"
                    )
                received = finite_nonnegative(row, "received_packets", location)
                valid = finite_nonnegative(row, "valid_packets", location)
                if received != valid:
                    raise ValueError(f"{location}: valid/received packet mismatch")
                for field in ANOMALIES:
                    if finite_nonnegative(row, field, location) != 0:
                        raise ValueError(f"{location}: {field} is non-zero")
                metrics = {
                    field: finite_nonnegative(row, field, location) for field in METRICS
                }
                key = (row["variant"], frame_size, repetition)
                if key in seen_in_file:
                    raise ValueError(f"{location}: duplicate repetition for this point")
                seen_in_file.add(key)
                source_id = f"{csv_path}:{line_number}"
                point_sources.setdefault((row["variant"], frame_size), set()).add(source_id)
                samples.append(Sample(
                    benchmark=row["benchmark"], variant=row["variant"],
                    frame_size=frame_size, repetition=repetition, metrics=metrics,
                    source=source_id,
                ))
    if len(build_modes) != 1:
        raise ValueError(f"result set mixes build modes: {sorted(build_modes)}")
    build_mode = next(iter(build_modes))
    if build_mode not in {"release", "validation"}:
        raise ValueError(f"unsupported build mode: {build_mode}")
    deficient = [
        f"{variant}/{size}={len(sources)}"
        for (variant, size), sources in sorted(point_sources.items())
        if len(sources) < min_repetitions
    ]
    if deficient:
        raise ValueError(
            f"fewer than {min_repetitions} repetitions: " + ", ".join(deficient)
        )
    return ValidatedResults(tuple(samples), build_mode, hashes)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, action="append", required=True)
    parser.add_argument("--min-repetitions", type=int, default=5)
    parser.add_argument("--loss-threshold-pct", type=float, default=0.01)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = load_and_validate(
        args.input, args.min_repetitions, args.loss_threshold_pct,
    )
    points: dict[str, int] = {}
    for sample in result.samples:
        key = f"{sample.variant}/{sample.frame_size}"
        points[key] = points.get(key, 0) + 1
    payload = {
        "build_mode": result.build_mode,
        "minimum_repetitions": args.min_repetitions,
        "loss_threshold_pct": args.loss_threshold_pct,
        "passed": True,
        "points": dict(sorted(points.items())),
        "samples": len(result.samples),
        "source_sha256": result.source_sha256,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
