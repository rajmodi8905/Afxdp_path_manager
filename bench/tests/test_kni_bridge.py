#!/usr/bin/env python3
"""Regression tests for the Stage 13 KNI compatibility baseline."""

from __future__ import annotations

import importlib.util
import platform
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "bench/baselines/kni_bridge"
SPEC = importlib.util.spec_from_file_location("kni_audit", BASE / "audit.py")
assert SPEC and SPEC.loader
AUDIT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(AUDIT)

PATCH_SHA = "a2eb371526f9a3c60d315f5c17a0e23d85a8a09860c29d94ea02befac5490641"
MANIFEST = {
    "dpdk_version": "20.05.0",
    "source_sha": AUDIT.SOURCE_SHA,
    "kernel_release": platform.release(),
    "compatibility_scope": "kernel-api-only",
    "patch": {"sha256": PATCH_SHA},
    "module": {"vermagic": platform.release() + " SMP mod_unload"},
}
APP_LOG = (
    '{"kni_ready":true,"interface":"amma_kni0","iova_mode":"va"}\n'
    '{"userspace_to_kernel_packets":1,"frame_length":60,'
    '"ether_type":"0x88b5"}\n'
)
BEFORE = {"rx_packets": 0, "rx_bytes": 0, "rx_dropped": 0}
AFTER = {"rx_packets": 1, "rx_bytes": 60, "rx_dropped": 1}
INTERFACE = [{"ifname": "amma_kni0", "operstate": "UP"}]
MODULE = {"name": "rte_kni", "loaded": True, "refcount": 1}
ROUTE = "default via 10.0.62.1 dev enp68s0f0np0\n"


class KniBridgeTests(unittest.TestCase):
    def analyze(self, **overrides):
        values = {
            "manifest": MANIFEST,
            "app_log": APP_LOG,
            "before": BEFORE,
            "after": AFTER,
            "interface": INTERFACE,
            "module_state": MODULE,
            "route_before": ROUTE,
            "route_after": ROUTE,
            "patch_sha256": PATCH_SHA,
        }
        values.update(overrides)
        return AUDIT.analyze(**values)

    def test_accepts_userspace_to_kernel_counter_path(self):
        result = self.analyze()
        self.assertTrue(result["passed"], result["errors"])
        self.assertEqual(result["counter_delta"]["rx_packets"], 1)
        self.assertEqual(result["counter_delta"]["rx_dropped"], 1)
        self.assertEqual(
            result["visibility_evidence"],
            "kernel netdev RX packet and byte counters",
        )

    def test_rejects_absent_kernel_visibility(self):
        result = self.analyze(after=BEFORE)
        self.assertFalse(result["passed"])
        self.assertTrue(any("did not observe" in error for error in result["errors"]))

    def test_rejects_unpinned_source(self):
        manifest = {**MANIFEST, "source_sha": "0" * 40}
        result = self.analyze(manifest=manifest)
        self.assertFalse(result["passed"])
        self.assertTrue(any("source SHA" in error for error in result["errors"]))

    def test_patch_scope_and_checksum_are_frozen(self):
        patch = BASE / "kni_compat/linux-5.9-6.8.patch"
        self.assertEqual(AUDIT.sha256(patch), PATCH_SHA)
        paths = [
            line.removeprefix("--- a/")
            for line in patch.read_text(encoding="utf-8").splitlines()
            if line.startswith("--- a/")
        ]
        self.assertEqual(
            paths,
            [
                "kernel/linux/kni/compat.h",
                "kernel/linux/kni/kni_dev.h",
                "kernel/linux/kni/kni_misc.c",
                "kernel/linux/kni/kni_net.c",
            ],
        )

    def test_scripts_never_install(self):
        text = "\n".join(
            (BASE / name).read_text(encoding="utf-8")
            for name in ("setup.sh", "build_kni.sh", "run.sh", "cleanup.sh")
        )
        for forbidden in (
            "apt-get",
            "apt install",
            "dnf install",
            "yum install",
            "pip install",
            "make install",
            "depmod",
            "update-initramfs",
        ):
            self.assertNotIn(forbidden, text)


if __name__ == "__main__":
    unittest.main()
