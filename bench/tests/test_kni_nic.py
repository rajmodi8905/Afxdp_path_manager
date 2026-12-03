#!/usr/bin/env python3
"""Regression tests for the Stage 14 KNI physical recirculation audit."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AUDIT_PATH = ROOT / "bench/baselines/kni_nic/audit.py"
SPEC = importlib.util.spec_from_file_location("kni_nic_audit", AUDIT_PATH)
assert SPEC and SPEC.loader
AUDIT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(AUDIT)

EXPECTED = 1000
VALIDATION = {
    "passed": True,
    "expected_packets": EXPECTED,
    "valid_packets": EXPECTED,
    "send_path_id": 10,
    "expected_path_id": 11,
    "expected_hop_count": 4,
    "frame_size": 64,
    "wrong_magic": 0,
    "wrong_path_id": 0,
    "wrong_hop_count": 0,
    "duplicates": 0,
    "out_of_order_packets": 0,
    "missing_sequence_numbers": 0,
    "malformed_packets": 0,
}
DPDK = {
    "benchmark_packets": EXPECTED,
    "nf1_packets": EXPECTED,
    "nf2_packets": EXPECTED,
    "kni_enqueued": EXPECTED,
    "kni_enqueue_drops": 0,
    "wrong_magic": 0,
    "wrong_path_id": 0,
    "wrong_hop_count": 0,
    "hop_failures": 0,
    "duplicates": 0,
    "out_of_order_packets": 0,
    "missing_sequence_numbers": 0,
}
REFLECTOR = {
    "benchmark_rx": 2 * EXPECTED,
    "recirculation_transitions": EXPECTED,
    "final_packets": EXPECTED,
    "invalid_state": 0,
}
NF = {
    "benchmark_packets": EXPECTED,
    "benchmark_hop_failures": 0,
    "drops": 0,
}
NATIVE = {"passed": True, "native_nfs": [NF, NF]}
BEFORE = {"rx_packets": 0, "rx_bytes": 0, "rx_dropped": 0}
AFTER = {"rx_packets": EXPECTED, "rx_bytes": 60000, "rx_dropped": 0}
KERNEL_PATH = {
    "interface": "amma_kni0",
    "egress": "enp129s0f0np0",
    "mechanism": "tc-clsact-mirred",
    "ether_type": "0x88b5",
}
KERNEL_FILTER = [{
    "kind": "flower",
    "options": {
        "actions": [{
            "kind": "mirred",
            "mirred_action": "redirect",
            "to_dev": "enp129s0f0np0",
            "stats": {"packets": EXPECTED, "drops": 0},
        }],
    },
}]
MANIFEST = {
    "source_sha": AUDIT.SOURCE_SHA,
    "compatibility_scope": "kernel-api-only",
}
ROUTE = "default via 10.0.62.1 dev enp68s0f0np0\n"


class KniNicTests(unittest.TestCase):
    def analyze(self, **overrides):
        values = {
            "validation": VALIDATION,
            "dpdk": DPDK,
            "reflector": REFLECTOR,
            "native": NATIVE,
            "kni_before": BEFORE,
            "kni_after": AFTER,
            "kernel_path": KERNEL_PATH,
            "kernel_filter": KERNEL_FILTER,
            "manifest": MANIFEST,
            "route_before": ROUTE,
            "route_after": ROUTE,
            "dut_afxdp": "enp129s0f0np0",
        }
        values.update(overrides)
        return AUDIT.analyze(**values)

    def test_accepts_one_transition_and_four_hops(self):
        result = self.analyze()
        self.assertTrue(result["passed"], result["errors"])
        self.assertTrue(result["exactly_one_recirculation_transition"])

    def test_rejects_duplicate_recirculation(self):
        reflector = {**REFLECTOR, "recirculation_transitions": EXPECTED + 1}
        result = self.analyze(reflector=reflector)
        self.assertFalse(result["passed"])
        self.assertFalse(result["exactly_one_recirculation_transition"])

    def test_rejects_wrong_final_hop_count(self):
        validation = {**VALIDATION, "expected_hop_count": 3}
        result = self.analyze(validation=validation)
        self.assertFalse(result["passed"])

    def test_rejects_kni_kernel_drop(self):
        after = {**AFTER, "rx_dropped": 1}
        result = self.analyze(kni_after=after)
        self.assertFalse(result["passed"])

    def test_rejects_kernel_redirect_drop(self):
        kernel_filter = [{
            **KERNEL_FILTER[0],
            "options": {
                "actions": [{
                    **KERNEL_FILTER[0]["options"]["actions"][0],
                    "stats": {"packets": EXPECTED, "drops": 1},
                }],
            },
        }]
        result = self.analyze(kernel_filter=kernel_filter)
        self.assertFalse(result["passed"])


if __name__ == "__main__":
    unittest.main()
