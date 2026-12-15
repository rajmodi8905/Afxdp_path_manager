#!/usr/bin/env python3
"""Regression tests for system-efficiency normalization."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "bench/efficiency/summarize.py"
SPEC = importlib.util.spec_from_file_location("efficiency", PATH)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(MODULE)
COLLECT_PATH = ROOT / "bench/efficiency/collect.py"
COLLECT_SPEC = importlib.util.spec_from_file_location("efficiency_collect", COLLECT_PATH)
assert COLLECT_SPEC and COLLECT_SPEC.loader
COLLECT = importlib.util.module_from_spec(COLLECT_SPEC)
COLLECT_SPEC.loader.exec_module(COLLECT)


class EfficiencyTests(unittest.TestCase):
    def test_computes_required_normalizations(self):
        perf = {"cycles": 1000, "instructions": 2000, "cache_references": 100,
                "cache_misses": 10, "context_switches": 20,
                "cpu_migrations": 1, "task_clock_ms": 1500}
        attribution = {"passed": True, "active_core_equivalents": 1.5,
            "required_components": ["native", "kernel-networking"],
            "components": [
                {"component": "native", "domain": "userspace", "cpu_time_ns": 10},
                {"component": "kernel-networking", "domain": "kernel", "cpu_time_ns": 5}]}
        result = MODULE.analyze(perf, attribution, 100, 2)
        self.assertEqual(result["cycles_per_packet"], 10)
        self.assertEqual(result["cache_miss_rate"], 0.1)
        self.assertEqual(result["context_switches_per_million_packets"], 200000)
        self.assertEqual(result["aggregate_cpu_utilization_pct"], 150)
        self.assertEqual(len(result["kernel_components"]), 1)

    def test_rejects_missing_component_evidence(self):
        perf = {key: 1 for key in MODULE.EVENTS.values()}
        attribution = {"passed": True, "active_core_equivalents": 1,
            "required_components": ["kni"], "components": []}
        with self.assertRaises(ValueError):
            MODULE.analyze(perf, attribution, 1, 1)

    def test_cpu_and_softirq_attribution(self):
        self.assertEqual(COLLECT.parse_cpu_set("24-25,27"), {24, 25, 27})
        before_cpu = {24: (10, 0, 2, 20, 0, 1, 1, 0)}
        after_cpu = {24: (15, 0, 5, 22, 0, 2, 3, 0)}
        delta = COLLECT.cpu_deltas(before_cpu, after_cpu, {24}, 1.0)
        self.assertGreater(delta["kernel_cpu_time_ns"], 0)
        self.assertGreater(delta["active_core_equivalents"], 0)
        softirq = COLLECT.softirq_delta(
            {"NET_RX": {24: 10}, "NET_TX": {24: 2}},
            {"NET_RX": {24: 15}, "NET_TX": {24: 3}}, {24})
        self.assertEqual(softirq, {"NET_RX": 5, "NET_TX": 1})
        self.assertTrue(COLLECT.has_evidence(
            {"cpu_time_ns": 0, "softirq": softirq}))


if __name__ == "__main__":
    unittest.main()
