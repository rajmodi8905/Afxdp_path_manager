#!/usr/bin/env python3

import importlib.util
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "native_only_audit", ROOT / "bench/manager/native_only/audit.py"
)
assert SPEC and SPEC.loader
AUDIT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(AUDIT)


GOOD_LOG = """\
AFXDP_BUILD_INFO_BEGIN
port0=dut0
port1=disabled
benchmark_mode=native-only
onvm_chain_length=0
AFXDP_BUILD_INFO_END
{"native_only_audit":true,"phase":"workers-started","passed":true,"port1_enabled":false,"port1_workload_counters_present":false,"port1_rx_workers":0,"port1_tx_workers":0,"port1_rx_worker_cpu_ns":0,"port1_tx_worker_cpu_ns":0,"onvm_control_initialized":false,"onvm_nf_processes":0,"native_nf_instances":1,"native_rx_workers":1,"native_tx_workers":0}
{"port":"port0","rx_packets":1000,"tx_packets":1000,"rx_dropped":0,"tx_dropped":0,"fill_exhausted":0,"allocator_exhausted":0,"holder_exhausted":0,"invalid_frame_returns":0,"duplicate_frame_returns":0,"wrong_slice_returns":0,"illegal_frame_transitions":0,"kernel_rx_dropped":0}
{"native_nf":0,"rx_packets":1000,"tx_packets":1000,"drops":0,"rx_ring_full":0,"tx_ring_full":0,"rx_ring_high_water":0,"tx_ring_high_water":0}
"""


class NativeOnlyAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.snapshot = Path(self.directory.name) / "processes.txt"
        self.snapshot.write_text(
            "100 1 onvm_mgr_combined manager\n200 1 bash shell\n",
            encoding="utf-8",
        )
        self.validation = {
            "passed": True,
            "expected_packets": 1000,
            "valid_packets": 1000,
            "wrong_hop_count": 0,
        }

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_accepts_isolated_native_mode(self) -> None:
        result = AUDIT.analyze(
            GOOD_LOG, self.validation, 1, 100, [self.snapshot]
        )
        self.assertTrue(result["passed"], result["errors"])
        self.assertEqual(result["port1_counter_records"], 0)
        self.assertEqual(result["manager_children"], [])

    def test_rejects_port1_worker_and_child(self) -> None:
        self.snapshot.write_text(
            "100 1 onvm_mgr_combined manager\n"
            "101 100 simple_forward secondary\n",
            encoding="utf-8",
        )
        bad = GOOD_LOG.replace(
            '"port1_rx_workers":0', '"port1_rx_workers":1'
        ) + "ONVM compatibility RX thread started\n"
        result = AUDIT.analyze(bad, self.validation, 1, 100, [self.snapshot])
        self.assertFalse(result["passed"])
        self.assertTrue(result["manager_children"])
        self.assertTrue(any("Port 1" in error for error in result["errors"]))


if __name__ == "__main__":
    unittest.main()
