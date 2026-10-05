#!/usr/bin/env python3
"""Tests for the fail-closed master benchmark runner."""

from __future__ import annotations

import csv
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

RUNNER_PATH = Path(__file__).resolve().parents[1] / "run.py"
SPEC = importlib.util.spec_from_file_location("bench_master_runner", RUNNER_PATH)
assert SPEC and SPEC.loader
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


class MasterRunnerTests(unittest.TestCase):
    def write_child(self, directory: Path, **overrides: str) -> dict[str, object]:
        directory.mkdir()
        (directory / "audit.json").write_text(
            json.dumps({"passed": True}), encoding="utf-8"
        )
        (directory / "metadata.json").write_text(
            json.dumps({"build_mode": "release", "frame_size": 64}),
            encoding="utf-8",
        )
        row = {
            "frame_size": "64", "loss_pct": "0", "correctness_pass": "true",
            "wrong_magic": "0", "wrong_path_id": "0", "wrong_hop_count": "0",
            "duplicates": "0", "out_of_order_packets": "0",
            "missing_sequence_numbers": "0", "malformed_packets": "0",
        }
        row.update(overrides)
        with (directory / "result.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(row))
            writer.writeheader()
            writer.writerow(row)
        return {"audit": "audit.json", "csv": "result.csv"}

    def test_parse_sizes_accepts_unique_wire_sizes(self) -> None:
        self.assertEqual(runner.parse_sizes("64,128,1518"), [64, 128, 1518])

    def test_parse_sizes_rejects_duplicates_and_out_of_range(self) -> None:
        for value in ("64,64", "63", "1519", "not-a-size"):
            with self.subTest(value=value), self.assertRaises(Exception):
                runner.parse_sizes(value)

    def test_valid_child_is_returned(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "child"
            spec = self.write_child(directory)
            row = runner.validate_child(directory, spec, 0.01, 64)
            self.assertEqual(row["correctness_pass"], "true")

    def test_every_correctness_failure_is_rejected(self) -> None:
        failures = {
            "correctness_pass": "false", "loss_pct": "nan", "wrong_magic": "1",
            "wrong_path_id": "1", "wrong_hop_count": "1", "duplicates": "1",
            "out_of_order_packets": "1", "missing_sequence_numbers": "1",
            "malformed_packets": "1", "frame_size": "128",
        }
        for field, value in failures.items():
            with self.subTest(field=field), tempfile.TemporaryDirectory() as temporary:
                directory = Path(temporary) / "child"
                spec = self.write_child(directory, **{field: value})
                with self.assertRaises(ValueError):
                    runner.validate_child(directory, spec, 0.01, 64)

    def test_audit_and_release_metadata_are_required(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "child"
            spec = self.write_child(directory)
            (directory / "audit.json").write_text(
                json.dumps({"passed": False}), encoding="utf-8"
            )
            with self.assertRaises(ValueError):
                runner.validate_child(directory, spec, 0.01, 64)
            (directory / "audit.json").write_text(
                json.dumps({"passed": True}), encoding="utf-8"
            )
            (directory / "metadata.json").write_text(
                json.dumps({"build_mode": "validation", "frame_size": 64}),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                runner.validate_child(directory, spec, 0.01, 64)


if __name__ == "__main__":
    unittest.main()
