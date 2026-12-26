#!/usr/bin/env python3
"""Regression tests for automatic sustainable-throughput search."""

from __future__ import annotations

import csv
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SEARCH = ROOT / "bench/throughput/search.py"
SPEC = importlib.util.spec_from_file_location("throughput_search", SEARCH)
assert SPEC and SPEC.loader
SEARCH_MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SEARCH_MODULE)

FAKE_RUNNER = r'''#!/usr/bin/env python3
import argparse
import json
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--frame-size", type=int, required=True)
parser.add_argument("--load-percent", type=float, required=True)
parser.add_argument("--duration", type=int, required=True)
parser.add_argument("--output", type=Path, required=True)
parser.add_argument("--repetition", type=int, required=True)
args = parser.parse_args()
wire_bits = (args.frame_size + 20) * 8
line_pps = 100000 * 1_000_000 / wire_bits
offered = round(line_pps * args.load_percent / 100 * args.duration)
received = offered if args.load_percent <= 63 else int(offered * 0.99)
args.output.mkdir(parents=True, exist_ok=True)
(args.output / "point.json").write_text(json.dumps({
    "schema_version": 1,
    "frame_size": args.frame_size,
    "requested_load_percent": args.load_percent,
    "duration_seconds": args.duration,
    "offered_packets": offered,
    "received_packets": received,
    "correctness_pass": True,
}) + "\n", encoding="utf-8")
'''


class ThroughputSearchTests(unittest.TestCase):
    def run_search(self, root: Path) -> subprocess.CompletedProcess[str]:
        runner = root / "runner.py"
        runner.write_text(FAKE_RUNNER, encoding="utf-8")
        runner.chmod(0o755)
        return subprocess.run(
            [
                sys.executable, str(SEARCH), "--point-runner", str(runner),
                "--output", str(root / "result"), "--frame-sizes", "64",
                "--duration", "1", "--repetitions", "2",
            ],
            check=False, capture_output=True, text=True,
        )

    def test_locates_knee_and_uses_wire_rate(self):
        with tempfile.TemporaryDirectory(prefix="afxdp-throughput-") as temp:
            root = Path(temp)
            completed = self.run_search(root)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            summary = json.loads(
                (root / "result/throughput-summary.json").read_text(
                    encoding="utf-8"
                )
            )
            frame = summary["frames"][0]
            self.assertTrue(frame["saturation_knee_located"])
            self.assertEqual(frame["wire_bits_per_packet"], 84 * 8)
            self.assertEqual(
                frame["highest_sustainable"]["requested_load_percent"], 63
            )
            self.assertEqual(
                frame["highest_zero_loss"]["requested_load_percent"], 63
            )
            self.assertIn(63, frame["measured_load_percent"])
            self.assertIn(64, frame["measured_load_percent"])

            with (root / "result/throughput-points.csv").open(
                    encoding="utf-8", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), 2 * (6 + 24))
            self.assertTrue(all(row["generator_pass"] == "True" for row in rows))

    def test_rejects_generator_rate_shortfall(self):
        point = SEARCH_MODULE.evaluate_point(
            {
                "schema_version": 1,
                "frame_size": 64,
                "requested_load_percent": 50,
                "duration_seconds": 1,
                "offered_packets": 1,
                "received_packets": 1,
                "correctness_pass": True,
            },
            64, 50, 1, 100000, 0.01, 1.0, Path("point"),
        )
        self.assertFalse(point["generator_pass"])
        self.assertFalse(point["sustainable"])

    def test_resume_reuses_point_artifacts(self):
        with tempfile.TemporaryDirectory(prefix="afxdp-throughput-") as temp:
            root = Path(temp)
            first = self.run_search(root)
            self.assertEqual(first.returncode, 0, first.stderr)
            runner = root / "runner.py"
            runner.write_text("#!/usr/bin/env python3\nraise SystemExit(9)\n",
                              encoding="utf-8")
            completed = subprocess.run(
                [
                    sys.executable, str(SEARCH), "--point-runner", str(runner),
                    "--output", str(root / "result"), "--frame-sizes", "64",
                    "--duration", "1", "--repetitions", "2", "--resume",
                ],
                check=False, capture_output=True, text=True,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)


if __name__ == "__main__":
    unittest.main()
