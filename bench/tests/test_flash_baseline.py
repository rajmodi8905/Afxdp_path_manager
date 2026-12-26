#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import pathlib
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
BASE = ROOT / "bench/baselines/flash_vanilla"

class FlashBaselineTests(unittest.TestCase):
    def test_pin_and_patch_checksum(self) -> None:
        values = {}
        for line in (ROOT / "bench/third_party/versions.lock").read_text(encoding="utf-8").splitlines():
            key, value = line.split("=", 1)
            values[key] = value
        self.assertEqual(values["FLASH_REPOSITORY"], "https://github.com/networkedsystemsIITB/flash.git")
        self.assertRegex(values["FLASH_COMMIT"], r"^[0-9a-f]{40}$")
        digest = hashlib.sha256((BASE / "flash-benchmark.patch").read_bytes()).hexdigest()
        self.assertEqual(digest, values["FLASH_PATCH_SHA256"])

    def test_stock_kernel_config_and_labels(self) -> None:
        config = json.loads((BASE / "amma-config.json").read_text(encoding="utf-8"))
        umem = config["umem"][0]
        self.assertEqual(umem["ifname"], "__DUT_AF_XDP__")
        self.assertEqual(umem["xdp_flags"], "d")
        self.assertEqual(umem["bind_flags"], "z")
        self.assertEqual(umem["mode"], "m")
        self.assertEqual(config["route"], {"0": []})
        runner = (BASE / "run_afxdp_us.sh").read_text(encoding="utf-8")
        self.assertIn("must not be described as FLASH zero-copy chaining", runner)

    def test_afxdp_us_fails_closed(self) -> None:
        result = subprocess.run([str(BASE / "run_afxdp_us.sh")], text=True,
                                capture_output=True, check=False)
        self.assertEqual(result.returncode, 78)
        self.assertEqual(result.stdout, "")
        self.assertIn("unavailable at the pinned FLASH SHA", result.stderr)
        self.assertIn("must not be described as FLASH zero-copy chaining", result.stderr)

    def test_setup_has_no_install_or_kernel_path(self) -> None:
        setup = (BASE / "setup.sh").read_text(encoding="utf-8")
        forbidden = ("apt ", "apt-get", "dnf ", "yum ", "pip install",
                     "meson install", "ninja install", "flash_kernel/install")
        for token in forbidden:
            self.assertNotIn(token, setup)
        self.assertNotIn("sudo", setup)

    def test_patch_matches_fairness_contract(self) -> None:
        patch = (BASE / "flash-benchmark.patch").read_text(encoding="utf-8")
        for token in ("NUM_FRAMES (64 * 1024)", "BATCH_SIZE 256",
                      "rx_size = 8192u", "FLASH_BENCH_SKIP_NIC_SETUP",
                      "FLASH_BENCH_READY", "kernel_routes=disabled"):
            self.assertIn(token, patch)

if __name__ == "__main__":
    unittest.main()
