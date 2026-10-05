#!/usr/bin/env python3
"""Tests for deterministic result validation, aggregation, and plotting."""

from __future__ import annotations

import csv
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from bench.analysis import plot_all, summarize, validate

VARIANTS = (
    "xdp_redirect", "dpdk_l2fwd", "combined_manager_native_only",
    "flash_vanilla", "combined_manager_onvm_only", "upstream_open_netvm",
    "direct_internal_handoff", "kni_physical_recirculation",
)
FIELDS = (
    "schema_version", "benchmark", "variant", "frame_size", "run",
    "correctness_pass", "loss_pct", "received_packets", "valid_packets",
    *validate.ANOMALIES, *validate.METRICS,
)


class AnalysisTests(unittest.TestCase):
    def make_results(self, root: Path, repetitions: int = 5) -> Path:
        root.mkdir()
        (root / "metadata.json").write_text(
            json.dumps({"build_mode": "release"}), encoding="utf-8"
        )
        csv_path = root / "summary.csv"
        with csv_path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            writer.writeheader()
            for variant_index, variant in enumerate(VARIANTS, start=1):
                for frame_index, frame_size in enumerate((64, 1518), start=1):
                    for repetition in range(1, repetitions + 1):
                        base = variant_index * 100 + frame_index * 10 + repetition
                        row = {
                            "schema_version": 1, "benchmark": f"fixture-{variant_index}",
                            "variant": variant, "frame_size": frame_size,
                            "run": repetition, "correctness_pass": "true",
                            "loss_pct": 0, "received_packets": 1000,
                            "valid_packets": 1000,
                            **{field: 0 for field in validate.ANOMALIES},
                            **{metric: base * (index + 1)
                               for index, metric in enumerate(validate.METRICS)},
                        }
                        writer.writerow(row)
        return root

    def test_five_repetitions_are_validated_and_summarized(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = self.make_results(Path(temporary) / "raw")
            validated = validate.load_and_validate([source], 5)
            self.assertEqual(len(validated.samples), 80)
            rows = summarize.summarize_samples(validated.samples)
            point = next(row for row in rows if row["variant"] == "xdp_redirect"
                         and row["frame_size"] == 64 and row["metric"] == "rx_gbps")
            self.assertEqual(point["repetitions"], 5)
            self.assertEqual(point["median"], 113)
            self.assertEqual((point["minimum"], point["maximum"]), (111, 115))

    def test_less_than_five_repetitions_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = self.make_results(Path(temporary) / "raw", repetitions=4)
            with self.assertRaisesRegex(ValueError, "fewer than 5 repetitions"):
                validate.load_and_validate([source], 5)

    def test_packet_anomaly_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = self.make_results(Path(temporary) / "raw")
            csv_path = source / "summary.csv"
            with csv_path.open(encoding="utf-8", newline="") as stream:
                rows = list(csv.DictReader(stream))
            rows[0][validate.ANOMALIES[0]] = "1"
            with csv_path.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=FIELDS)
                writer.writeheader()
                writer.writerows(rows)
            with self.assertRaisesRegex(ValueError, "non-zero"):
                validate.load_and_validate([source], 5)

    def test_excess_loss_and_count_mismatch_fail_closed(self) -> None:
        for field, value, message in (
            ("loss_pct", "0.02", "exceeds"),
            ("valid_packets", "999", "mismatch"),
        ):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as temporary:
                source = self.make_results(Path(temporary) / "raw")
                csv_path = source / "summary.csv"
                with csv_path.open(encoding="utf-8", newline="") as stream:
                    rows = list(csv.DictReader(stream))
                rows[0][field] = value
                with csv_path.open("w", encoding="utf-8", newline="") as stream:
                    writer = csv.DictWriter(stream, fieldnames=FIELDS)
                    writer.writeheader()
                    writer.writerows(rows)
                with self.assertRaisesRegex(ValueError, message):
                    validate.load_and_validate([source], 5)

    def test_deleting_and_regenerating_figures_is_byte_identical(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = self.make_results(base / "raw")
            output = base / "figures"
            command = [
                sys.executable, str(Path(plot_all.__file__).resolve()),
                "--input", str(source), "--output", str(output),
            ]
            subprocess.run(command, check=True, capture_output=True, text=True)
            first = sorted(output.glob("figure-*.svg"))
            first_hashes = {
                path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in first
            }
            self.assertEqual(set(first_hashes), {f"figure-{letter}.svg" for letter in "abcdef"})
            shutil.rmtree(output)
            subprocess.run(command, check=True, capture_output=True, text=True)
            second = sorted(output.glob("figure-*.svg"))
            second_hashes = {
                path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in second
            }
            self.assertEqual(first_hashes, second_hashes)
            for path in second:
                contents = path.read_text(encoding="utf-8")
                self.assertIn("median", contents)
                self.assertIn("min–max", contents)
                ET.parse(path)


if __name__ == "__main__":
    unittest.main()
