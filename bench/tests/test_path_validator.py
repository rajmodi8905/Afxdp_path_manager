#!/usr/bin/env python3
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

COMMON = Path(__file__).resolve().parents[1] / "common"
sys.path.insert(0, str(COMMON))

import path_validator as pv


class PacketFormatTests(unittest.TestCase):
    def test_network_order_round_trip(self):
        encoded = pv.pack_header(
            0x01020304, 0x1234, 4, 0x0102030405060708
        )
        self.assertEqual(
            encoded.hex(),
            "414d4d4101020304000412340102030405060708",
        )
        self.assertEqual(
            pv.BenchHeader.unpack(encoded),
            pv.BenchHeader(
                pv.BENCH_MAGIC,
                0x01020304,
                4,
                0x1234,
                0x0102030405060708,
            ),
        )

    def test_sequence_anomalies_are_counted(self):
        validator = pv.PathValidator(expected_path=7, expected_hops=4, first_sequence=0)
        for sequence in (0, 2, 2, 1):
            validator.observe(
                pv.BenchHeader(pv.BENCH_MAGIC, sequence, 4, 7, 0)
            )
        result = validator.result()
        self.assertEqual(result["duplicates"], 1)
        self.assertEqual(result["out_of_order_packets"], 1)
        self.assertEqual(result["missing_sequence_numbers"], 0)
        self.assertFalse(result["passed"])

    def test_uint32_wrap_has_no_false_gap(self):
        validator = pv.PathValidator(
            expected_path=9, expected_hops=4, first_sequence=0xFFFFFFFE
        )
        for sequence in (0xFFFFFFFE, 0xFFFFFFFF, 0, 1):
            validator.observe(
                pv.BenchHeader(pv.BENCH_MAGIC, sequence, 4, 9, 0)
            )
        result = validator.result()
        self.assertEqual(result["missing_sequence_numbers"], 0)
        self.assertEqual(result["out_of_order_packets"], 0)
        self.assertTrue(result["passed"])

    def test_removed_nf_fails_cli_gate(self):
        script = COMMON / "path_validator.py"
        with tempfile.TemporaryDirectory(prefix="afxdp-bench-validator-") as temp:
            fixture = Path(temp) / "three-hop.jsonl"
            output = Path(temp) / "result.json"
            fixture.write_text(
                "".join(
                    json.dumps(
                        {
                            "magic": pv.BENCH_MAGIC,
                            "sequence": sequence,
                            "hop_count": 3,
                            "path_id": 11,
                            "tx_timestamp": sequence,
                        }
                    )
                    + "\n"
                    for sequence in range(4)
                ),
                encoding="utf-8",
            )
            completed = subprocess.run(
                [
                    sys.executable,
                    str(script),
                    "--input-jsonl",
                    str(fixture),
                    "--expected-path",
                    "11",
                    "--expected-hops",
                    "4",
                    "--first-sequence",
                    "0",
                    "--output",
                    str(output),
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(completed.returncode, 1, completed.stdout)
            result = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(result["wrong_hop_count"], 4)
            self.assertEqual(result["valid_packets"], 0)
            self.assertFalse(result["passed"])


if __name__ == "__main__":
    unittest.main()
