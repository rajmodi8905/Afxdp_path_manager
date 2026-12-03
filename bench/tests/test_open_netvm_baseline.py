#!/usr/bin/env python3
"""Regression tests for the Stage 10 pristine OpenNetVM baseline."""

from __future__ import annotations

import hashlib
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "bench/baselines/open_netvm"
SPEC = importlib.util.spec_from_file_location("open_netvm_audit", BASE / "audit.py")
assert SPEC and SPEC.loader
AUDIT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(AUDIT)

MANIFEST = {
    "open_netvm": {
        "repository": AUDIT.ONVM_REPOSITORY,
        "commit": AUDIT.ONVM_COMMIT,
        "head": AUDIT.ONVM_COMMIT,
        "status_porcelain": "",
    },
    "dpdk": {
        "repository": AUDIT.DPDK_REPOSITORY,
        "commit": AUDIT.DPDK_COMMIT,
        "head": AUDIT.DPDK_COMMIT,
        "status_porcelain": "",
        "mlx5_pmd": True,
    },
    "patch_state": "clean (no upstream source patches)",
    "benchmark_nf_location": "external to upstream checkout",
    "dependency_installation": False,
    "compatibility_shims": [{
        "name": "mlx5_rss_key_length",
        "scope": "rte_eth_dev_configure initialization only",
        "source_sha256": AUDIT.RSS_SHIM_SHA256,
    }],
}
VALIDATION = {
    "passed": True,
    "expected_packets": 100,
    "valid_packets": 100,
    "out_of_order_packets": 0,
}
MANAGER_LOG = """2026-09-30 00:00:00,amma_l2fwd,1,1,30,0,W,0,100,100,100,100,0,0,0,0,0,100,0,0,0,0,0,0
2026-09-30 00:00:00,amma_l2fwd,2,2,31,0,W,0,100,100,100,100,0,0,0,0,100,0,0,0,0,0,0,0
"""
NF_LOGS = [
    "AMMA_NF_FINAL mode=next destination=2 packets=100 benchmark_packets=100 hop_failures=0\n",
    "AMMA_NF_FINAL mode=out destination=0 packets=100 benchmark_packets=100 hop_failures=0\n",
]
SNAPSHOT = """/cache/onvm/onvm_mgr/build/onvm_mgr -l 27-29
/cache/amma_onvm_l2fwd --proc-type=secondary --next-service 2
/cache/amma_onvm_l2fwd --proc-type=secondary --out-port 0
"""


class OpenNetVMBaselineTests(unittest.TestCase):
    def analyze(self, manifest=MANIFEST, validation=VALIDATION):
        return AUDIT.analyze(
            manifest,
            validation,
            MANAGER_LOG,
            NF_LOGS,
            [SNAPSHOT],
            100,
            "default via 10.0.62.1 dev enp68s0f0np0\n",
            "default via 10.0.62.1 dev enp68s0f0np0\n",
            ["7: port0: <UP>\n", "8: port1: <UP>\n"],
        )

    def test_accepts_clean_pinned_two_nf_path(self):
        result = self.analyze()
        self.assertTrue(result["passed"], result["errors"])
        self.assertEqual([row["rx"] for row in result["manager_services"]], [100, 100])

    def test_rejects_dirty_upstream_tree(self):
        manifest = {
            **MANIFEST,
            "open_netvm": {**MANIFEST["open_netvm"], "status_porcelain": " M onvm.c"},
        }
        result = self.analyze(manifest=manifest)
        self.assertFalse(result["passed"])
        self.assertTrue(any("status" in error for error in result["errors"]))

    def test_rejects_sequence_failure(self):
        result = self.analyze(validation={**VALIDATION, "passed": False,
                                          "out_of_order_packets": 1})
        self.assertFalse(result["passed"])
        self.assertTrue(any("sequence/path/hop" in error for error in result["errors"]))

    def test_official_pins_and_shim_checksum(self):
        values = {}
        for line in (ROOT / "bench/third_party/versions.lock").read_text(
                encoding="utf-8").splitlines():
            key, value = line.split("=", 1)
            values[key] = value
        self.assertEqual(values["OPEN_NETVM_COMMIT"], AUDIT.ONVM_COMMIT)
        self.assertEqual(values["OPEN_NETVM_DPDK_COMMIT"], AUDIT.DPDK_COMMIT)
        digest = hashlib.sha256((BASE / "mlx5_rss_compat.c").read_bytes()).hexdigest()
        self.assertEqual(digest, AUDIT.RSS_SHIM_SHA256)

    def test_setup_never_installs_or_patches_upstream(self):
        setup = (BASE / "setup.sh").read_text(encoding="utf-8")
        for token in ("apt ", "apt-get", "dnf ", "yum ", "pip install",
                      "make install", "git apply", "patch -p"):
            self.assertNotIn(token, setup)
        self.assertNotIn("sudo", setup)
        self.assertIn("status --porcelain", setup)
        self.assertIn("--wrap=rte_eth_dev_configure", setup)


if __name__ == "__main__":
    unittest.main()
