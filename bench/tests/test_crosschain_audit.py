#!/usr/bin/env python3
"""Regression tests for Stage 11 cross-runtime handoff auditing."""

from __future__ import annotations

import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "crosschain_audit", ROOT / "bench/manager/crosschain/audit.py"
)
assert SPEC and SPEC.loader
AUDIT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(AUDIT)

VALIDATION = {
    "passed": True,
    "expected_packets": 1000,
    "valid_packets": 1000,
    "frame_size": 64,
    "expected_hops": 4,
}
CROSSCHAIN = {
    "crosschain_ready": True,
    "mode": "o2a",
    "handoff_mechanism": "zero-copy",
    "afxdp_to_dpdk_mechanism": "zero-copy-umem-frame-as-mbuf",
    "dpdk_to_afxdp_mechanism": "zero-copy-mbuf-frame-as-umem",
    "handoff_descriptor_conversion": True,
    "dpdk_to_afxdp_handoffs": 1000,
    "afxdp_to_dpdk_handoffs": 0,
    "handoff_packets": 1000,
    "handoff_bytes": 60000,
    "handoff_zero_copy_packets": 1000,
    "handoff_copy_packets": 0,
    "handoff_copy_bytes": 0,
    "unsupported_mbuf": 0,
    "handoff_failures": 0,
    "handoff_ring_full": 0,
    "handoff_no_buffer": 0,
    "handoff_batch_count": 125,
    "handoff_batch_packets": 1000,
    "benchmark_dpdk_to_afxdp_handoffs": 1000,
    "benchmark_afxdp_to_dpdk_handoffs": 0,
    "benchmark_handoff_packets": 1000,
    "benchmark_handoff_bytes": 60000,
    "benchmark_handoff_copy_packets": 0,
    "benchmark_handoff_copy_bytes": 0,
    "a2o_enqueued": 0,
    "a2o_dequeued": 0,
    "o2a_enqueued": 1000,
    "o2a_dequeued": 1000,
    "a2o_ring_full": 0,
    "a2o_desc_exhausted": 0,
    "a2o_mbuf_exhausted": 0,
    "a2o_import_drops": 0,
    "o2a_ring_full": 0,
    "o2a_desc_exhausted": 0,
    "o2a_frame_exhausted": 0,
    "o2a_import_drops": 0,
    "malformed_desc": 0,
    "wrong_owner_slice": 0,
    "hop_guard_rejects": 0,
}


def manager_log(crosschain=CROSSCHAIN):
    records = [
        {"native_nf": 0, "benchmark_packets": 1000,
         "benchmark_hop_failures": 0, "drops": 0,
         "rx_ring_full": 0, "tx_ring_full": 0},
        {"native_nf": 1, "benchmark_packets": 1000,
         "benchmark_hop_failures": 0, "drops": 0,
         "rx_ring_full": 0, "tx_ring_full": 0},
        crosschain,
    ]
    return "\n".join([
        "AFXDP_BUILD_INFO_BEGIN",
        "benchmark_mode=combined",
        "port0=enp129s0f0np0",
        "port1=enp129s0f1np1",
        "native_chain_length=2",
        "onvm_chain_length=2",
        "AFXDP_BUILD_INFO_END",
        *(json.dumps(record) for record in records),
    ])


NF_LOGS = [
    "AMMA_BENCH_FINAL nf=simple_forward benchmark_packets=1000 hop_failures=0\n",
    "AMMA_BENCH_FINAL nf=bridge benchmark_packets=1000 hop_failures=0\n",
]
SNAPSHOT = """100 1 onvm_mgr /repo/onvm_mgr
101 100 simple_forward /repo/simple_forward --proc-type=secondary
102 100 bridge /repo/bridge --proc-type=secondary
"""


class CrosschainAuditTests(unittest.TestCase):
    def analyze(self, log=None, validation=VALIDATION):
        return AUDIT.analyze(
            log if log is not None else manager_log(),
            validation,
            NF_LOGS,
            100,
            [SNAPSHOT, SNAPSHOT],
            "default via 10.0.62.1 dev enp68s0f0np0\n",
            "default via 10.0.62.1 dev enp68s0f0np0\n",
            ["7: port0: <UP> prog/xdp id 1\n",
             "8: port1: <UP> prog/xdp id 2\n"],
        )

    def test_accepts_exact_zero_copy_four_nf_run(self):
        result = self.analyze()
        self.assertTrue(result["passed"], result["errors"])
        self.assertEqual(
            result["mechanism_conclusion"],
            "zero copy with descriptor conversion: the packet's own UMEM "
            "frame crosses as an mbuf; no payload copy",
        )

    def test_rejects_nonzero_historical_reserve_counter(self):
        result = self.analyze(log=manager_log({**CROSSCHAIN, "o2a_frame_reserve_blocked": 1}))
        self.assertFalse(result["passed"])
        self.assertIn("historical cross-chain frame reserve blocked", result["errors"])

    def test_rejects_any_payload_copy(self):
        cross = {**CROSSCHAIN, "handoff_mechanism": "single-copy",
                 "handoff_zero_copy_packets": 999,
                 "handoff_copy_packets": 1}
        result = self.analyze(log=manager_log(cross))
        self.assertFalse(result["passed"])
        self.assertTrue(any("mechanism" in error for error in result["errors"]))

    def test_rejects_unsupported_mbuf(self):
        cross = {**CROSSCHAIN, "unsupported_mbuf": 1}
        result = self.analyze(log=manager_log(cross))
        self.assertFalse(result["passed"])

    def test_rejects_missing_handoff(self):
        cross = {**CROSSCHAIN,
                 "benchmark_dpdk_to_afxdp_handoffs": 999,
                 "benchmark_handoff_packets": 999}
        result = self.analyze(log=manager_log(cross))
        self.assertFalse(result["passed"])
        self.assertTrue(any("handoff_packets" in error for error in result["errors"]))

    def test_rejects_wrong_hop_contract(self):
        result = self.analyze(validation={**VALIDATION, "expected_hops": 3})
        self.assertFalse(result["passed"])
        self.assertTrue(any("four NF hops" in error for error in result["errors"]))


if __name__ == "__main__":
    unittest.main()
