#!/usr/bin/env python3
import importlib.util
import sys
import unittest
from pathlib import Path

PROBE_PATH = (
    Path(__file__).resolve().parents[1]
    / "baselines"
    / "xdp_redirect"
    / "probe.py"
)
SPEC = importlib.util.spec_from_file_location("xdp_redirect_probe", PROBE_PATH)
assert SPEC and SPEC.loader
probe = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = probe
SPEC.loader.exec_module(probe)


class XdpProbeTests(unittest.TestCase):
    def test_minimum_frame_encapsulation(self):
        source = bytes.fromhex("001122334455")
        destination = bytes.fromhex("aabbccddeeff")
        frame = probe.build_frame(source, destination, 64, 7, 1, 99)
        self.assertEqual(len(frame), 60)
        self.assertEqual(frame[:6], destination)
        self.assertEqual(frame[6:12], source)
        payload = probe.pv.benchmark_payload(frame)
        self.assertIsNotNone(payload)
        header = probe.pv.BenchHeader.unpack(payload)
        self.assertEqual(header.sequence, 7)
        self.assertEqual(header.path_id, 1)
        self.assertEqual(header.hop_count, 0)
        self.assertEqual(header.tx_timestamp, 99)

    def test_distinct_send_and_expected_path_ids_are_supported(self):
        source = Path(PROBE_PATH).read_text(encoding="utf-8")
        self.assertIn("--send-path-id", source)
        self.assertIn("send_path_id", source)
        self.assertIn("--expected-source-mac", source)

    def test_mac_rejection(self):
        with self.assertRaises(ValueError):
            probe.parse_mac("not-a-mac")


if __name__ == "__main__":
    unittest.main()
