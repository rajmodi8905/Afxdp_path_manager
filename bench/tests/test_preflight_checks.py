"""A denied inspection must never certify a clean benchmark interface."""

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CHECKER = Path(__file__).resolve().parents[1] / "common/preflight_checks.py"


class PreflightChecksTests(unittest.TestCase):
    def setUp(self):
        interface = {
            "name": "test0", "exists": True, "pci_matches": True,
            "expected_pci": "0000:81:00.0", "pci": "0000:81:00.0",
            "numa_node": "3", "operstate": "up",
            "ethtool": {"returncode": 0, "stdout": "Speed: 100000Mb/s"},
            "fec": {"returncode": 0, "stderr": ""},
            "channels": {"returncode": 0, "stderr": ""},
            "statistics": {"returncode": 0, "stderr": ""},
            "irq_affinity": [{"irq": "1"}],
            "link": {"returncode": 0, "stdout": "test0: UP"},
        }
        self.metadata = {
            "configuration": {"DUT_NUMA": "3", "GEN_NUMA": "3",
                              "BENCH_MIN_FREE_HUGEPAGES_2M": "384"},
            "interfaces": {"DUT_AF_XDP": interface},
            "hugepages": {"nodes": {
                "/sys/devices/system/node/node3/hugepages/hugepages-2048kB":
                {"free_hugepages": "1024"}}},
            "cpu": {"governors": ["performance"], "smt_active": "0"},
            "stale_processes": [],
        }

    def evaluate(self, metadata):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "metadata.json"
            target = Path(directory) / "checks.json"
            source.write_text(json.dumps(metadata))
            process = subprocess.run([sys.executable, str(CHECKER), str(source),
                                      str(target)], capture_output=True, text=True)
            report = json.loads(target.read_text())
            self.assertEqual(process.returncode, 0 if report["passed"] else 1)
            return report

    def test_observed_clean_interface_passes(self):
        self.assertTrue(self.evaluate(self.metadata)["passed"])

    def test_denied_or_empty_xdp_inspection_fails(self):
        for result in ({"returncode": 1, "stdout": ""},
                       {"returncode": 0, "stdout": ""},
                       {"returncode": 1, "stdout": "test0: UP"}):
            with self.subTest(result=result):
                metadata = copy.deepcopy(self.metadata)
                metadata["interfaces"]["DUT_AF_XDP"]["link"] = result
                self.assertIn("DUT_AF_XDP.xdp_clean",
                              self.evaluate(metadata)["failures"])

    def test_existing_xdp_attachment_fails(self):
        self.metadata["interfaces"]["DUT_AF_XDP"]["link"]["stdout"] += " xdp id 12"
        self.assertIn("DUT_AF_XDP.xdp_clean",
                      self.evaluate(self.metadata)["failures"])

    def test_failed_speed_command_cannot_pass_from_partial_output(self):
        self.metadata["interfaces"]["DUT_AF_XDP"]["ethtool"]["returncode"] = 1
        self.assertIn("DUT_AF_XDP.speed", self.evaluate(self.metadata)["failures"])


if __name__ == "__main__":
    unittest.main()
