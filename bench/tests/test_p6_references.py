#!/usr/bin/env python3
"""Static checks for the P6 reference variants (no NIC, no root)."""
from __future__ import annotations

import hashlib
import importlib.util
import os
import pathlib
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
FLASH = ROOT / "bench/baselines/flash_vanilla"
DPDK = ROOT / "bench/baselines/dpdk2411_af_xdp"
sys.path.insert(0, str(ROOT / "bench/capacity"))
import capacity_support as cs  # noqa: E402

REFS = ("flash_afxdp_us_fixed_2", "flash_afxdp_us_fixed_4", "dpdk2411_af_xdp_testpmd")


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(path.parent))
    spec.loader.exec_module(module)
    return module


def lock(path):
    return dict(line.split("=", 1) for line in path.read_text().splitlines()
                if line and not line.startswith("#"))


class P6ReferenceTests(unittest.TestCase):
    def test_fix_patch_pinned_and_app_only(self):
        values = lock(ROOT / "bench/third_party/versions.lock")
        patch = (FLASH / "afxdp-us-fixes.patch").read_bytes()
        self.assertEqual(hashlib.sha256(patch).hexdigest(), values["FLASH_US_FIX_PATCH_SHA256"])
        files = {line.split(" b/")[-1] for line in patch.decode().splitlines()
                 if line.startswith("diff --git")}
        self.assertEqual(files, {"examples/unit-tests/userspace-chain.c"})
        text = patch.decode()
        for token in ("cfg->done = &done;", "calloc(1, size)", "static __thread __u32 nb_frags",
                      "increment_benchmark_hop", "egress_kick", "socket_id == cfg->total_sockets - 1"):
            self.assertIn(token, text)

    def test_vanilla_afxdp_us_still_fails_closed(self):
        result = subprocess.run([str(FLASH / "run_afxdp_us.sh")], capture_output=True, text=True)
        self.assertEqual(result.returncode, 78)

    def test_patched_build_is_separate_and_labelled(self):
        setup = (FLASH / "setup_afxdp_us.sh").read_text()
        self.assertIn("bench/.build/flash_afxdp_us", setup)
        self.assertIn('"vanilla_flash": False', setup)
        for token in ("sudo", "apt ", "apt-get", "ninja install", "meson install", "flash_kernel/install"):
            self.assertNotIn(token, setup)
        runner = (FLASH / "run.sh").read_text()
        self.assertIn("FLASH-AF_XDP-US-patched-not-vanilla", runner)

    def test_registries_agree(self):
        os.environ.setdefault("BENCH_CONFIG", str(ROOT / "bench/config/amma.env"))
        run_point = load(ROOT / "bench/paper/run_point.py", "run_point_p6")
        runners = run_point.point_runners({})
        text = (ROOT / "bench/paper/measure_point.py").read_text()
        for variant in REFS:
            self.assertTrue((ROOT / "bench" / runners[variant]).is_file(), variant)
            self.assertIn(f'"{variant}":', text)
        ndrpdr = (ROOT / "bench/review/ndrpdr.py").read_text()
        self.assertIn("REFERENCE_VARIANTS = ('flash_afxdp_us_fixed_2', 'flash_afxdp_us_fixed_4', "
                      "'dpdk2411_af_xdp_testpmd')", ndrpdr)

    def test_steering_sends_every_flow_to_queue_zero_for_afxdp_us(self):
        for variant, stages in cs.FLASH_US_STAGES.items():
            self.assertEqual({cs.steering_queue(variant, f, stages) for f in range(cs.FLOWS)}, {0})
            self.assertEqual(cs.steered_roles(variant), ["DUT_AF_XDP"])
        self.assertEqual([cs.steering_queue("xdp_tx", f, 8) for f in range(9)], [0, 1, 2, 3, 4, 5, 6, 7, 0])
        self.assertEqual(cs.steered_roles("dpdk2411_af_xdp_testpmd"), ["DUT_AF_XDP"])

    def test_steering_readback_uses_variant_queue(self):
        source, destination = "08:c0:eb:00:00:01", "08:c0:eb:bf:ef:ca"
        blocks = []
        for f, location in enumerate((100, 101, 102)):
            blocks.append(f"Filter: {location}\n\tFlow Type: Raw Ethernet\n"
                          f"\tSrc MAC addr: {cs.flow_mac(source, f)} mask: 00:00:00:00:00:00\n"
                          f"\tDest MAC addr: {destination} mask: 00:00:00:00:00:00\n"
                          "\tEthertype: 0x88B5 mask: 0x0\n\tAction: Direct to queue 0\n")
        listing = "Total 3 rules\n\n" + "\n".join(blocks)
        cs.verify_steering_listing(listing, source, destination, 2, [100, 101, 102], "flash_afxdp_us_fixed_2")
        with self.assertRaises(RuntimeError):
            cs.verify_steering_listing(listing, source, destination, 2, [100, 101, 102], "xdp_tx")

    def test_dpdk_lock_and_setup_never_install_packages(self):
        values = lock(DPDK / "versions.lock")
        self.assertEqual(values["DPDK2411_VERSION"], "24.11.8")
        self.assertRegex(values["DPDK2411_SHA256"], r"^[0-9a-f]{64}$")
        self.assertRegex(values["DPDK2411_TAG_COMMIT"], r"^[0-9a-f]{40}$")
        setup = (DPDK / "setup.sh").read_text()
        for token in ("sudo", "apt ", "apt-get", "pip install", "dnf ", "yum "):
            self.assertNotIn(token, setup)
        self.assertIn("net/af_xdp", setup)
        runner = (DPDK / "run.sh").read_text()
        for token in ("--forward-mode=macswap", "queue_count=1", "--rxq=1", "--txq=1", "--no-pci"):
            self.assertIn(token, runner)

    def test_shell_syntax(self):
        for path in (FLASH / "run.sh", FLASH / "run_us2.sh", FLASH / "run_us4.sh",
                     FLASH / "setup_afxdp_us.sh", DPDK / "setup.sh", DPDK / "run.sh"):
            subprocess.run(["bash", "-n", str(path)], check=True)


if __name__ == "__main__":
    unittest.main()
