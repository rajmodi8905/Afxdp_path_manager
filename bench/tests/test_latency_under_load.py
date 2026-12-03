#!/usr/bin/env python3
"""Regression tests for latency-under-load orchestration."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DRIVER = ROOT / "bench/latency/run.py"

RUNNER = r'''#!/usr/bin/env python3
import argparse, json
from pathlib import Path
p = argparse.ArgumentParser()
p.add_argument("--frame-size", type=int, required=True)
p.add_argument("--offered-pps", type=float, required=True)
p.add_argument("--duration", type=int, required=True)
p.add_argument("--output", type=Path, required=True)
p.add_argument("--repetition", type=int, required=True)
p.add_argument("--load-label", required=True)
a = p.parse_args(); a.output.mkdir(parents=True, exist_ok=True)
(a.output / "load.json").write_text(json.dumps({"schema_version": 1,
 "frame_size": a.frame_size, "target_offered_pps": a.offered_pps,
 "actual_offered_pps": a.offered_pps}) + "\n", encoding="utf-8")
samples = [10 + a.repetition, 20 + a.repetition, 30 + a.repetition, 40 + a.repetition]
(a.output / "latency-us.txt").write_text("".join(f"{x}\n" for x in samples), encoding="utf-8")
(a.output / "validation.json").write_text(json.dumps({"passed": True,
 "valid_packets": len(samples), "expected_path_id": 4, "expected_hop_count": 4,
 "wrong_magic": 0, "wrong_path_id": 0, "wrong_hop_count": 0, "duplicates": 0,
 "out_of_order_packets": 0, "missing_sequence_numbers": 0,
 "malformed_packets": 0}) + "\n", encoding="utf-8")
'''


class LatencyUnderLoadTests(unittest.TestCase):
    def test_collects_all_required_validated_distributions(self):
        with tempfile.TemporaryDirectory(prefix="afxdp-latency-") as temp:
            root = Path(temp)
            throughput = root / "throughput.json"
            throughput.write_text(json.dumps({"frames": [{"frame_size": 64,
                "highest_sustainable": {"mean_rx_mpps": 1.0}}]}) + "\n",
                encoding="utf-8")
            runner = root / "runner.py"
            runner.write_text(RUNNER, encoding="utf-8"); runner.chmod(0o755)
            completed = subprocess.run([
                sys.executable, str(DRIVER), "--throughput-summary", str(throughput),
                "--point-runner", str(runner), "--output", str(root / "result"),
                "--duration", "1", "--repetitions", "2"], check=False,
                capture_output=True, text=True)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            summary = json.loads((root / "result/latency-summary.json").read_text(
                encoding="utf-8"))
            self.assertTrue(summary["passed"])
            self.assertEqual(len(summary["groups"]), 4)
            self.assertEqual([group["target_offered_pps"] for group in summary["groups"]],
                             [1000, 500000, 900000, 990000])
            self.assertTrue(all(group["validation_pass"] for group in summary["groups"]))
            self.assertTrue(all(group["latency_samples"] == 8 for group in summary["groups"]))


if __name__ == "__main__":
    unittest.main()
