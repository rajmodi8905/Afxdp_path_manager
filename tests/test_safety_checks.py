"""Regression tests for fail-closed audits and optimized-Python validation."""

import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class SafetyChecks(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        for name in ("scripts", "analysis", "results", "onvm/onvm_mgr/afxdp"):
            shutil.copytree(ROOT / name, self.root / name,
                            ignore=shutil.ignore_patterns("build", "*.o", "__pycache__"))
        shutil.copy(ROOT / "onvm/onvm_mgr/main.c", self.root / "onvm/onvm_mgr/main.c")
        source_manifest = json.loads((ROOT / "results/provenance.json").read_text())
        for name in source_manifest["manager_source_sha256"]:
            destination = self.root / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / name, destination)
        # An explicit PATH without rg proves the scanner needs only base tools.
        self.bin = self.root / "bin"
        self.bin.mkdir()
        for name in ("bash", "dirname", "grep", "nm"):
            (self.bin / name).symlink_to(shutil.which(name))
        self.env = dict(os.environ, PATH=str(self.bin))

    def scan(self):
        return subprocess.run(
            [str(self.root / "scripts/check_combined_forbidden_paths.sh")],
            env=self.env, text=True, capture_output=True,
        )

    def test_clean_sources_pass_without_ripgrep(self):
        result = self.scan()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("PASS", result.stdout)

    def test_injected_payload_copy_fails_without_ripgrep(self):
        with (self.root / "onvm/onvm_mgr/afxdp/onvm_combined_dpdk.c").open("a") as stream:
            stream.write("\nvoid forbidden(void) { rte_memcpy(dst, src, len); }\n")
        result = self.scan()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("payload copy/allocation", result.stderr)
        self.assertNotIn("PASS", result.stdout)

    def test_missing_scanner_fails_closed(self):
        (self.bin / "grep").unlink()
        result = self.scan()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Missing source scanner", result.stderr)
        self.assertNotIn("PASS", result.stdout)

    def test_missing_source_fails_closed(self):
        (self.root / "onvm/onvm_mgr/afxdp/onvm_combined_dpdk.c").unlink()
        result = self.scan()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Source scanner failed", result.stderr)
        self.assertNotIn("PASS", result.stdout)

    def test_broken_binary_scan_fails_closed(self):
        binary = self.root / "onvm/onvm_mgr/build/onvm_mgr_combined"
        binary.parent.mkdir()
        binary.write_text("not an ELF executable\n")
        binary.chmod(0o755)
        result = self.scan()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Binary symbol scan failed", result.stderr)
        self.assertNotIn("PASS", result.stdout)

    def analysis(self, *args):
        return subprocess.run(
            [sys.executable, "-O", str(self.root / "analysis/results.py"), "--check", *args],
            text=True, capture_output=True,
        )

    def test_optimized_python_rejects_invalid_packet_integrity(self):
        path = self.root / "results/runs.csv"
        # Keep the evidence digest valid so this exercises semantic validation.
        with path.open() as stream:
            rows = list(csv.DictReader(stream))
        rows[0]["correctness_pass"] = "false"
        with path.open("w") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        import hashlib
        provenance = self.root / "results/provenance.json"
        source = json.loads(provenance.read_text())
        source["final_runs_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        provenance.write_text(json.dumps(source))
        result = self.analysis()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("correctness_pass failed", result.stderr)

    def test_source_edits_do_not_block_analysis_but_release_check_rejects(self):
        source = self.root / "onvm/onvm_mgr/afxdp/onvm_combined_dpdk.c"
        source.write_text(source.read_text() + "\n/* Future maintenance change. */\n")
        result = self.analysis()
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.analysis("--verify-release")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Frozen release source changed", result.stderr)

    def test_hardware_audit_failure_rejects_under_optimized_python(self):
        import hashlib
        directory = self.root / "results/hardware-review"
        manifest_path = directory / "gates.json"
        manifest = json.loads(manifest_path.read_text())
        entry = manifest["gates"][0]
        path = directory / entry["file"]
        record = json.loads(path.read_text())
        record["frame_audit"]["unaccounted"] = 1
        path.write_text(json.dumps(record))
        entry["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        manifest_path.write_text(json.dumps(manifest))
        result = subprocess.run(
            [sys.executable, "-O", str(self.root / "analysis/review_evidence.py")],
            text=True, capture_output=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Frame audit failed", result.stderr)

    def build_preflight(self, missing):
        sdk = self.root / "dpdk/x86_64-native-linuxapp-gcc"
        sdk.mkdir(parents=True)
        (sdk / ".config").touch()
        for name in ("make", "gcc", "clang", "pkg-config"):
            if name != missing:
                (self.bin / name).symlink_to(shutil.which(name))
        return subprocess.run(
            [str(self.root / "scripts/build.sh")],
            env=dict(self.env, RTE_SDK=str(sdk.parent)), text=True, capture_output=True,
        )

    def test_build_rejects_missing_clang(self):
        result = self.build_preflight("clang")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Missing build tool: clang", result.stderr)

    def test_build_rejects_missing_zlib(self):
        # Replace pkg-config with a probe that has every dependency except zlib.
        probe = self.bin / "pkg-config"
        probe.write_text('#!/bin/bash\n[[ $2 != zlib ]]\n')
        probe.chmod(0o755)
        result = self.build_preflight("pkg-config")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Missing development dependency: zlib", result.stderr)

    def test_flash_artifact_checksum_is_validated(self):
        artifact = self.root / "results/verification/flash-one-queue-20261202.json"
        artifact.write_text("{}")
        result = self.analysis()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Verification artifact changed", result.stderr)


if __name__ == "__main__":
    unittest.main()
