#!/usr/bin/env python3
"""Regression tests for the Stage 09 ONVM-only isolation audit."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "manager" / "onvm_only" / "audit.py"
SPEC = importlib.util.spec_from_file_location("onvm_only_audit", MODULE_PATH)
assert SPEC and SPEC.loader
AUDIT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(AUDIT)

BASE_LOG = """AFXDP_BUILD_INFO_BEGIN
benchmark_mode=onvm-only
port0=disabled
port1=enp129s0f1np1
native_chain_length=0
onvm_chain_length=2
AFXDP_BUILD_INFO_END
{"onvm_only_audit":true,"phase":"workers-started","passed":true,"port0_enabled":false,"port0_workload_counters_present":false,"native_rx_workers":0,"native_tx_workers":0,"native_nf_instances":0,"native_worker_cpu_ns":0,"port1_enabled":true,"port1_rx_workers":1,"port1_tx_workers":1,"onvm_control_initialized":true,"onvm_nf_processes":2}
{"port":"port1","rx_packets":100,"tx_packets":100,"zc_rx_packets":100,"zc_tx_packets":100,"copy_rx_packets":0,"copy_tx_packets":0,"unsupported_mbuf":0,"rx_dropped":0,"tx_dropped":0,"copy_rx_failures":0,"copy_tx_failures":0,"fill_exhausted":0,"allocator_exhausted":0,"mbuf_exhausted":0,"invalid_frame_returns":0,"duplicate_frame_returns":0,"wrong_slice_returns":0,"illegal_frame_transitions":0}
{"onvm_nf":1,"service":1,"rx_packets":100,"tx_packets":100,"rx_drops":0,"tx_drops":0}
{"onvm_nf":2,"service":2,"rx_packets":100,"tx_packets":100,"rx_drops":0,"tx_drops":0}
"""

VALIDATION = {
    "passed": True,
    "expected_packets": 100,
    "valid_packets": 100,
    "wrong_path": 0,
    "wrong_hops": 0,
}


class OnvmOnlyAuditTests(unittest.TestCase):
    def snapshot(self, directory: Path) -> Path:
        path = directory / "processes.txt"
        path.write_text(
            "101 50 simple_forward /repo/simple_forward --proc-type=secondary\n"
            "102 50 bridge /repo/bridge --proc-type=secondary\n",
            encoding="utf-8",
        )
        return path

    def test_accepts_isolated_two_nf_stream(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = self.snapshot(Path(tmp))
            result = AUDIT.analyze(BASE_LOG, VALIDATION, 50, [snapshot], "2: eth0: <UP>\n", 2)
        self.assertTrue(result["passed"], result["errors"])
        self.assertEqual(result["port1"]["zc_rx_packets"], 100)
        self.assertEqual(result["port1"]["copy_rx_packets"], 0)
        self.assertEqual(len(result["onvm_services"]), 2)

    def test_rejects_native_activity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = self.snapshot(Path(tmp))
            result = AUDIT.analyze(
                BASE_LOG + '{"native_nf":0,"rx_packets":100}\n',
                VALIDATION,
                50,
                [snapshot],
                "2: eth0: <UP>\n",
                2,
            )
        self.assertFalse(result["passed"])
        self.assertTrue(any("native NF" in error for error in result["errors"]))

    def test_rejects_missing_nf_hop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = self.snapshot(Path(tmp))
            bad_validation = dict(VALIDATION, passed=False, wrong_hops=100, valid_packets=0)
            result = AUDIT.analyze(BASE_LOG, bad_validation, 50, [snapshot], "", 2)
        self.assertFalse(result["passed"])
        self.assertTrue(any("path/hop" in error for error in result["errors"]))


if __name__ == "__main__":
    unittest.main()
