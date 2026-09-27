#!/usr/bin/env python3
import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

COMMON = Path(__file__).resolve().parents[1] / "common"


class ResultWriterTests(unittest.TestCase):
    def test_normalized_row(self):
        with tempfile.TemporaryDirectory(prefix="afxdp-result-writer-") as temp:
            root = Path(temp)
            metadata = root / "metadata.json"
            before = root / "before.json"
            after = root / "after.json"
            perf = root / "perf.csv"
            latency = root / "latency.json"
            validation = root / "validation.json"
            output = root / "row.csv"
            metadata.write_text(
                json.dumps(
                    {
                        "benchmark": "smoke",
                        "variant": "unit",
                        "frame_size": 64,
                        "run": 1,
                        "generator_type": "fixture",
                        "core_allocation": {"dut": "24-31"},
                    }
                ),
                encoding="utf-8",
            )
            before.write_text(
                json.dumps(
                    {"interfaces": {"dut0": {"sysfs": {"rx_packets": 100}}}}
                ),
                encoding="utf-8",
            )
            after.write_text(
                json.dumps(
                    {"interfaces": {"dut0": {"sysfs": {"rx_packets": 1090}}}}
                ),
                encoding="utf-8",
            )
            perf.write_text(
                "\n".join(
                    (
                        "10000;;cycles",
                        "20000;;instructions",
                        "300;;cache-references",
                        "30;;cache-misses",
                        "20;;context-switches",
                        "2;;cpu-migrations",
                        "900;msec;task-clock",
                    )
                )
                + "\n",
                encoding="utf-8",
            )
            latency.write_text(
                json.dumps(
                    {
                        "latency_samples": 4,
                        "latency_p50_us": 2.5,
                        "latency_p95_us": 3.85,
                        "latency_p99_us": 3.97,
                        "latency_p999_us": 3.997,
                    }
                ),
                encoding="utf-8",
            )
            validation.write_text(
                json.dumps({"passed": True, "valid_packets": 990}),
                encoding="utf-8",
            )
            completed = subprocess.run(
                [
                    sys.executable,
                    str(COMMON / "result_writer.py"),
                    "--metadata",
                    str(metadata),
                    "--perf",
                    str(perf),
                    "--counters-before",
                    str(before),
                    "--counters-after",
                    str(after),
                    "--rx-interface",
                    "dut0",
                    "--duration",
                    "1",
                    "--offered-packets",
                    "1000",
                    "--latency",
                    str(latency),
                    "--validation",
                    str(validation),
                    "--output",
                    str(output),
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            with output.open(encoding="utf-8", newline="") as stream:
                row = next(csv.DictReader(stream))
            self.assertEqual(row["received_packets"], "990")
            self.assertEqual(row["loss_pct"], "1")
            self.assertEqual(row["cycles_per_packet"], "10.101010101")
            self.assertEqual(row["context_switches_per_million_packets"], "20202.020202")
            self.assertEqual(row["correctness_pass"], "true")


if __name__ == "__main__":
    unittest.main()
