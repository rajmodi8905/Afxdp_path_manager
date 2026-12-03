#!/usr/bin/env python3
"""Regression tests for the Stage 12 full combined benchmark."""

from __future__ import annotations

import importlib.util
import json
import math
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


AUDIT = load_module(
    "combined_audit",
    ROOT / "bench/manager/combined/audit.py",
)
WARMUP = load_module(
    "combined_warmup",
    ROOT / "bench/manager/combined/warmup.py",
)

VALIDATION = {
    "passed": True,
    "expected_packets": 1000,
    "valid_packets": 1000,
    "expected_path_id": 4,
    "path_id": 4,
    "expected_hop_count": 4,
    "expected_hops": 4,
    "wrong_magic": 0,
    "wrong_path_id": 0,
    "wrong_hop_count": 0,
    "duplicates": 0,
    "out_of_order_packets": 0,
    "missing_sequence_numbers": 0,
    "malformed_packets": 0,
}
CROSSCHAIN = {
    "a2o_depth": 0,
    "o2a_depth": 0,
    "a2o_ring_high_water": 0,
    "o2a_ring_high_water": 32,
}
NATIVE = [
    {
        "native_nf": nf_id,
        "rx_ring_depth": 0,
        "tx_ring_depth": 0,
        "rx_ring_high_water": 32,
        "tx_ring_high_water": 32,
    }
    for nf_id in (0, 1)
]
SUMMARY = {
    "passed": True,
    "validation": VALIDATION,
    "crosschain": CROSSCHAIN,
    "native_nfs": NATIVE,
}
LATENCY = {
    "latency_samples": 1000,
    "latency_p50_us": 10.0,
    "latency_p95_us": 20.0,
    "latency_p99_us": 30.0,
    "latency_p999_us": 40.0,
}
ROW = {
    "benchmark": "b4-combined",
    "variant": "direct_internal_handoff",
    "generator": "raw-af-packet-cross-port-correctness-probe",
    "correctness_pass": "true",
    "offered_packets": "1000",
    "received_packets": "1000",
    "valid_packets": "1000",
    "loss_pct": "0",
    "wrong_magic": "0",
    "wrong_path_id": "0",
    "wrong_hop_count": "0",
    "duplicates": "0",
    "out_of_order_packets": "0",
    "missing_sequence_numbers": "0",
    "malformed_packets": "0",
    "offered_pps": "100",
    "offered_gbps": "0.0000672",
    "rx_pps": "100",
    "rx_gbps": "0.0000672",
    "cpu_cycles": "100000",
    "instructions": "200000",
    "cache_references": "1000",
    "cache_misses": "100",
    "context_switches": "10",
    "cpu_migrations": "1",
    "task_clock_ms": "10000",
    "cycles_per_packet": "100",
    "cache_misses_per_packet": "0.1",
    "context_switches_per_second": "1",
    "context_switches_per_million_packets": "10000",
}


def port_record(name: str) -> dict[str, object]:
    record: dict[str, object] = {
        "port": name,
        "rx_packets": 1500 if name == "port1" else 0,
        "tx_packets": 1500 if name == "port0" else 0,
    }
    record.update({field: 0 for field in AUDIT.PORT_FAILURE_FIELDS})
    return record


def manager_log(extra: dict[str, object] | None = None) -> str:
    records = [
        port_record("port0"),
        port_record("port1"),
        {
            "onvm_nf": 1,
            "service": 1,
            "rx_packets": 1500,
            "tx_packets": 1500,
            "rx_drops": 0,
            "tx_drops": 0,
            "rx_ring_depth": 0,
            "tx_ring_depth": 0,
        },
        {
            "onvm_nf": 2,
            "service": 2,
            "rx_packets": 1500,
            "tx_packets": 1500,
            "rx_drops": 0,
            "tx_drops": 0,
            "rx_ring_depth": 0,
            "tx_ring_depth": 0,
        },
    ]
    if extra is not None:
        records.append(extra)
    return "\n".join(json.dumps(record) for record in records)


class CombinedBenchmarkAuditTests(unittest.TestCase):
    def analyze(
        self,
        *,
        summary=SUMMARY,
        row=ROW,
        latency=LATENCY,
        log: str | None = None,
    ):
        return AUDIT.analyze(
            summary,
            row,
            latency,
            manager_log() if log is None else log,
        )

    def test_accepts_complete_four_nf_measurement(self):
        result = self.analyze()
        self.assertTrue(result["passed"], result["errors"])
        self.assertEqual(
            result["metric_names"]["latency"],
            "end-to-end closed-loop latency",
        )
        self.assertTrue(math.isfinite(float(result["normalized_result"]["rx_pps"])))

    def test_rejects_wrong_path(self):
        validation = {**VALIDATION, "path_id": 9, "expected_path_id": 9}
        result = self.analyze(summary={**SUMMARY, "validation": validation})
        self.assertFalse(result["passed"])
        self.assertTrue(any("path_id" in error for error in result["errors"]))

    def test_rejects_missing_perf_metric(self):
        result = self.analyze(row={**ROW, "cycles_per_packet": ""})
        self.assertFalse(result["passed"])
        self.assertTrue(any("cycles_per_packet" in error for error in result["errors"]))

    def test_rejects_port_drop(self):
        bad_port = port_record("port0")
        bad_port["tx_dropped"] = 1
        log = manager_log(bad_port)
        result = self.analyze(log=log)
        self.assertFalse(result["passed"])
        self.assertTrue(any("tx_dropped" in error for error in result["errors"]))

    def test_nonbenchmark_warmup_frame(self):
        frame = WARMUP.build_frame(
            bytes.fromhex("001122334455"),
            bytes.fromhex("aabbccddeeff"),
            64,
            7,
        )
        self.assertEqual(len(frame), 60)
        self.assertEqual(
            int.from_bytes(frame[12:14], "big"),
            WARMUP.NON_BENCHMARK_ETHERTYPE,
        )
        self.assertNotEqual(
            WARMUP.NON_BENCHMARK_ETHERTYPE,
            0x88B5,
        )


if __name__ == "__main__":
    unittest.main()
