"""Experiment E5: vendored upstream ONVM NFs, manager override, E5 check."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / "examples/upstream"
CONTROL = ROOT / "onvm/onvm_mgr/afxdp/onvm_combined_control.c"
sys.path.insert(0, str(ROOT / "bench/manager/combined"))
import e5_check as e5  # noqa: E402

VENDORED_SHA256 = {
    "payload_scan/payload_scan.c":
        "5886cf0831de3576079da974dcf0658bf15ba5a534fb4c03d66f6f7ca0b7142d",
    "aes_encrypt/aesencrypt.c":
        "c9c513de0cc25df6ecc1b5fc9212f8cac9ed9fa8b24a776b1eb19d2cb55a309b",
    "aes_encrypt/aes.c":
        "b7ed7d84ee04655f0d6f729b0b6921d916b0056830511c280ae1bfedbaa29704",
    "aes_encrypt/aes.h":
        "331b30c84dfd006c5a38f649a078d8f1bcb193ccac9ae52826608e6109fc6065",
    "nf_router/nf_router.c":
        "fbbae3d082b31e55ad0c88e24543f5b916d5921ad890cce3808690151d788850",
}

GEN_MAC = "02:00:00:00:00:01"   # generator TX source == generator RX interface
DUT_MAC = "02:00:00:00:00:02"   # DUT ingress; reflected into the source on egress


def compiler() -> str | None:
    return shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")


def manifest(**overrides):
    values = dict(frame_size=64, count=200, flows=8, blocked_flows=(2, 5),
                  signature="E5-BLOCK", run_nonce=4242, source_mac=GEN_MAC,
                  peer_mac=DUT_MAC, receive_mac=GEN_MAC,
                  expected_source_mac=DUT_MAC)
    values.update(overrides)
    return e5.make_manifest(**values)


def chain_output(m, sent=None):
    """Model of the E5 chain: payload_scan -i, aes_encrypt, MAC reflection."""
    sent = m["count"] if sent is None else sent
    signature = m["signature"].encode()
    keystream = e5.aes256_ctr_keystream(
        e5.UPSTREAM_AES_KEY, e5.UPSTREAM_AES_IV, e5.payload_length(m["frame_size"]))
    frames = []
    for sequence in range(sent):
        frame = e5.build_frame(m, sequence)
        payload = frame[e5.L4_PAYLOAD_OFFSET:]
        if e5.payload_scan_drops(payload, signature):
            continue
        encrypted = bytes(x ^ y for x, y in zip(payload, keystream))
        frames.append(frame[6:12] + frame[0:6] + frame[12:e5.L4_PAYLOAD_OFFSET]
                      + encrypted)
    return frames


class VendoredSourcesTest(unittest.TestCase):
    def test_sources_are_byte_identical_to_upstream(self):
        readme = (UPSTREAM / "README.md").read_text(encoding="utf-8")
        self.assertIn("61ce33a4ca6d3d7662bb091bdd8bcfc9a61c792d", readme)
        for relative, digest in VENDORED_SHA256.items():
            data = (UPSTREAM / relative).read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), digest, relative)
            self.assertIn(digest, readme, relative)
            self.assertIn(b"openNetVM", data[:400], relative)
            self.assertIn(b"BSD LICENSE", data[:400], relative)

    def test_no_other_sources_were_added(self):
        sources = sorted(str(path.relative_to(UPSTREAM))
                         for path in UPSTREAM.rglob("*")
                         if path.suffix in (".c", ".h") and "build" not in path.parts)
        self.assertEqual(sources, sorted(VENDORED_SHA256))

    def test_pinned_commit_matches_versions_lock(self):
        lock = (ROOT / "bench/third_party/versions.lock").read_text(encoding="utf-8")
        self.assertIn("OPEN_NETVM_COMMIT=61ce33a4ca6d3d7662bb091bdd8bcfc9a61c792d", lock)

    def test_upstream_lpm_and_ft_requests_are_not_served_by_the_manager(self):
        # README records why firewall/flow_tracker are excluded; keep it true.
        text = CONTROL.read_text(encoding="utf-8")
        body = text[text.index("process_messages(struct combined_onvm_control"):]
        body = body[:body.index("\n}\n")]
        self.assertNotIn("MSG_REQUEST_LPM_REGION", body)
        self.assertNotIn("MSG_REQUEST_FT", body)


class AesModelTest(unittest.TestCase):
    def test_fips197_aes256(self):
        self.assertEqual(
            e5.aes256_encrypt_block(bytes(range(32)),
                                    bytes.fromhex("00112233445566778899aabbccddeeff")).hex(),
            "8ea2b7ca516745bfeafc49904b496089")

    def test_sp800_38a_ctr_aes256(self):
        plaintext = bytes.fromhex(
            "6bc1bee22e409f96e93d7e117393172aae2d8a571e03ac9c9eb76fac45af8e51"
            "30c81c46a35ce411e5fbc1191a0a52eff69f2445df4f9b17ad2b417be66c3710")
        keystream = e5.aes256_ctr_keystream(
            e5.UPSTREAM_AES_KEY,
            bytes.fromhex("f0f1f2f3f4f5f6f7f8f9fafbfcfdfeff"), len(plaintext))
        self.assertEqual(
            bytes(x ^ y for x, y in zip(plaintext, keystream)).hex(),
            "601ec313775789a5b7a7f504bbf3d228f443e3ca4d62b59aca84e990cacaf5c5"
            "2b0930daa23de94ce87017ba2d84988ddfc9c58db67aada613c2dd08457941a6")

    def test_counter_wraps_like_increment_iv(self):
        keystream = e5.aes256_ctr_keystream(e5.UPSTREAM_AES_KEY, b"\xff" * 16, 32)
        self.assertEqual(keystream[16:], e5.aes256_encrypt_block(
            e5.UPSTREAM_AES_KEY, bytes(16)))

    @unittest.skipUnless(compiler(), "no C compiler")
    def test_keystream_matches_vendored_aes_c(self):
        driver = r"""
#include <stdio.h>
#include <stdlib.h>
#include "aes.h"
static void hex(const char *text, BYTE *out, size_t n) {
        for (size_t i = 0; i < n; i++) sscanf(text + 2 * i, "%2hhx", &out[i]);
}
int main(int argc, char **argv) {
        BYTE key[32], iv[16];
        WORD schedule[60];
        size_t n = strtoul(argv[1], NULL, 10);
        BYTE *buf = calloc(n + 1, 1);
        (void)argc;
        hex(argv[2], key, 32);
        hex(argv[3], iv, 16);
        aes_key_setup(key, schedule, 256);
        aes_encrypt_ctr(buf, n, buf, schedule, 256, iv);
        for (size_t i = 0; i < n; i++) printf("%02x", buf[i]);
        printf("\n");
        return 0;
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "driver.c"
            binary = Path(tmp) / "driver"
            source.write_text(driver, encoding="utf-8")
            subprocess.run([compiler(), "-std=gnu11", "-O2", "-w",
                            "-I", str(UPSTREAM / "aes_encrypt"), str(source),
                            str(UPSTREAM / "aes_encrypt/aes.c"), "-o", str(binary)],
                           check=True)
            for length in (0, 1, 15, 16, 17, 18, 31, 32, 33, 86, 470, 1472):
                output = subprocess.run(
                    [str(binary), str(length), e5.UPSTREAM_AES_KEY.hex(),
                     e5.UPSTREAM_AES_IV.hex()],
                    check=True, capture_output=True, text=True).stdout.strip()
                self.assertEqual(output, e5.aes256_ctr_keystream(
                    e5.UPSTREAM_AES_KEY, e5.UPSTREAM_AES_IV, length).hex(), length)

    def test_upstream_key_and_iv_match_vendored_source(self):
        text = (UPSTREAM / "aes_encrypt/aesencrypt.c").read_text(encoding="utf-8")
        key = re.search(r"key\[1\]\[32\] = \{\{(.*?)\}\};", text, re.S).group(1)
        iv = re.search(r"iv\[1\]\[16\] = \{\{(.*?)\}\};", text, re.S).group(1)
        parse = lambda body: bytes(int(item, 16) for item in re.findall(r"0x[0-9a-fA-F]+", body))
        self.assertEqual(parse(key), e5.UPSTREAM_AES_KEY)
        self.assertEqual(parse(iv), e5.UPSTREAM_AES_IV)


class FrameTest(unittest.TestCase):
    def test_frames_for_all_sizes(self):
        for size in (64, 65, 128, 512, 1024, 1518):
            m = manifest(frame_size=size, count=64)
            seen = set()
            for sequence in range(64):
                frame = e5.build_frame(m, sequence)
                self.assertEqual(len(frame), size - 4)
                self.assertEqual(e5.ipv4_checksum(frame[14:34]), 0)
                payload = frame[e5.L4_PAYLOAD_OFFSET:]
                self.assertEqual(payload.count(b"\0"), 1)
                self.assertTrue(payload.endswith(b"\0"))
                self.assertTrue(all(0x20 < byte < 0x7F for byte in payload[:-1]))
                blocked = sequence % 8 in (2, 5)
                self.assertEqual(e5.payload_scan_drops(payload, b"E5-BLOCK"), blocked)
                self.assertEqual(e5.frame_identity(frame, 4242), sequence)
                self.assertIsNone(e5.frame_identity(frame, 4243))
                seen.add(frame)
            self.assertEqual(len(seen), 64)

    def test_large_sequence_identity(self):
        m = manifest(count=e5.MAX_COUNT)
        for sequence in (65535, 65536, 0x12345678, e5.MAX_COUNT - 1):
            self.assertEqual(e5.frame_identity(e5.build_frame(m, sequence), 4242),
                             sequence)

    def test_signature_scan_reads_only_to_the_first_nul(self):
        self.assertFalse(e5.payload_scan_drops(b"abc\0E5-BLOCK\0", b"E5-BLOCK"))
        self.assertTrue(e5.payload_scan_drops(b"abE5-BLOCKc\0", b"E5-BLOCK"))

    def test_benchmark_frames_are_not_e5_frames(self):
        bench = bytes(12) + b"\x88\xb5" + bytes.fromhex("414d4d41") + bytes(42)
        self.assertIsNone(e5.frame_identity(bench, 4242))

    def test_manifest_validation(self):
        for overrides in (dict(signature="E5 BLOCK"), dict(signature="x" * 24),
                          dict(signature="abc.123"), dict(signature="E5-BLOCK-TOO-LONGX"),
                          dict(blocked_flows=(8,)), dict(flows=0), dict(count=0),
                          dict(run_nonce=80), dict(frame_size=63)):
            with self.assertRaises(ValueError, msg=overrides):
                manifest(**overrides)
        manifest(frame_size=128, signature="E5-BLOCK-TOO-LONGX")


class CheckTest(unittest.TestCase):
    def test_model_output_passes(self):
        m = manifest()
        result = e5.check_e5_frames(m, chain_output(m))
        self.assertTrue(result["passed"], result["errors"])
        self.assertEqual(result["expected_delivered"], 150)
        self.assertEqual(result["expected_dropped"], 50)
        self.assertEqual(result["valid"], 150)
        flows = {row["flow"]: row for row in result["per_flow"]}
        self.assertEqual(flows[2]["delivered_valid"], 0)
        self.assertEqual(flows[3]["delivered_valid"], 25)

    def test_model_output_passes_for_large_frames(self):
        m = manifest(frame_size=1518, count=40)
        self.assertTrue(e5.check_e5_frames(m, chain_output(m))["passed"])

    def test_ambient_traffic_is_ignored(self):
        m = manifest()
        other_run = chain_output(manifest(run_nonce=4243))[:5]
        arp = bytes(12) + b"\x08\x06" + bytes(46)
        result = e5.check_e5_frames(m, chain_output(m) + other_run + [arp, b"x"])
        self.assertTrue(result["passed"], result["errors"])
        self.assertEqual(result["ambient"], 7)

    def test_partial_send(self):
        m = manifest()
        result = e5.check_e5_frames(m, chain_output(m, sent=100), sent=100)
        self.assertTrue(result["passed"], result["errors"])
        late = e5.check_e5_frames(m, chain_output(m), sent=100)
        self.assertFalse(late["passed"])
        self.assertGreater(late["unknown_sequence"], 0)

    def failing(self, kind, frames, m=None):
        m = m or manifest()
        result = e5.check_e5_frames(m, frames)
        self.assertFalse(result["passed"])
        self.assertGreaterEqual(result[kind], 1, result)
        return result

    def test_signature_frame_delivered(self):
        m = manifest()
        keystream = e5.aes256_ctr_keystream(e5.UPSTREAM_AES_KEY, e5.UPSTREAM_AES_IV, 18)
        leaked = e5.build_frame(m, 2)
        leaked = (leaked[6:12] + leaked[0:6] + leaked[12:42]
                  + bytes(x ^ y for x, y in zip(leaked[42:], keystream)))
        self.failing("signature_delivered", chain_output(m) + [leaked])

    def test_missing_frame(self):
        frames = chain_output(manifest())
        result = self.failing("missing", frames[:10] + frames[11:])
        self.assertEqual(result["missing"], 1)

    def test_unencrypted_payload(self):
        m = manifest()
        frames = chain_output(m)
        plain = e5.build_frame(m, 0)
        frames[0] = plain[6:12] + plain[0:6] + plain[12:]
        self.failing("payload_not_encrypted", frames)

    def test_double_encryption_reads_as_plaintext(self):
        m = manifest()
        keystream = e5.aes256_ctr_keystream(e5.UPSTREAM_AES_KEY, e5.UPSTREAM_AES_IV, 18)
        frames = chain_output(m)
        frames[1] = frames[1][:42] + bytes(x ^ y for x, y in zip(frames[1][42:], keystream))
        self.failing("payload_not_encrypted", frames)

    def test_corrupted_payload(self):
        frames = chain_output(manifest())
        frames[3] = frames[3][:-1] + bytes((frames[3][-1] ^ 1,))
        self.failing("payload_corrupted", frames)

    def test_changed_header(self):
        frames = chain_output(manifest())
        frames[4] = frames[4][:22] + b"\x3f" + frames[4][23:]  # TTL
        self.failing("header_mismatch", frames)

    def test_unreflected_mac(self):
        m = manifest()
        frames = chain_output(m)
        frames[5] = frames[5][6:12] + frames[5][0:6] + frames[5][12:]
        self.failing("wrong_mac", frames)

    def test_duplicate(self):
        frames = chain_output(manifest())
        self.failing("duplicates", frames + frames[:1])

    def test_truncated_frame(self):
        frames = chain_output(manifest())
        frames[6] = frames[6][:-2]
        self.failing("wrong_length", frames)


class AuditTest(unittest.TestCase):
    def write_run(self, tmp, m, frames, sent, log):
        probe_dir = Path(tmp) / "e5"
        probe_dir.mkdir()
        (probe_dir / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
        (probe_dir / "probe.json").write_text(
            json.dumps({"sent": sent, "receive_errors": []}), encoding="utf-8")
        (probe_dir / "received.hex").write_text(
            "".join(frame.hex() + "\n" for frame in frames), encoding="utf-8")
        log_path = Path(tmp) / "manager.log"
        log_path.write_text(log, encoding="utf-8")
        return probe_dir, log_path

    LOG = ("[AFXDP INFO] ONVM service 1 NF binary override: /r/a.sh\n"
           "[AFXDP INFO] ONVM service 2 NF binary override: /r/b.sh\n"
           "[AFXDP INFO] ONVM NF READY: instance=1 service=1\n"
           "[AFXDP INFO] ONVM NF READY: instance=2 service=2\n")
    BINARIES = {1: "/r/a.sh", 2: "/r/b.sh"}

    def test_audit_passes(self):
        m = manifest()
        with tempfile.TemporaryDirectory() as tmp:
            probe_dir, log = self.write_run(tmp, m, chain_output(m), m["count"], self.LOG)
            result = e5.audit_e5_run(probe_dir, log, self.BINARIES)
            self.assertTrue(result["passed"], result["errors"])
            output = Path(tmp) / "summary.json"
            with contextlib.redirect_stdout(io.StringIO()):
                status = e5.main(["audit", "--probe-dir", str(probe_dir),
                                  "--manager-log", str(log), "--expect-binary", "1=/r/a.sh",
                                  "--expect-binary", "2=/r/b.sh", "--output", str(output)])
            self.assertEqual(status, 0)
            self.assertTrue(json.loads(output.read_text(encoding="utf-8"))["passed"])

    def test_audit_requires_the_override_and_ready(self):
        m = manifest()
        with tempfile.TemporaryDirectory() as tmp:
            log = self.LOG.replace("/r/b.sh", "/stock/bridge").replace("service=2", "")
            probe_dir, log_path = self.write_run(tmp, m, chain_output(m), m["count"], log)
            result = e5.audit_e5_run(probe_dir, log_path, self.BINARIES)
            self.assertFalse(result["passed"])
            self.assertEqual(len(result["manager_log_errors"]), 2)

    def test_audit_rejects_a_short_send(self):
        m = manifest()
        with tempfile.TemporaryDirectory() as tmp:
            probe_dir, log = self.write_run(tmp, m, chain_output(m, 150), 150, self.LOG)
            self.assertFalse(e5.audit_e5_run(probe_dir, log, self.BINARIES)["passed"])


HELPER_DRIVER = r"""
#include <errno.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define COMBINED_ONVM_MAX_NFS 8
#define AFXDP_LOG_INFO(fmt, ...) fprintf(stdout, "[AFXDP INFO] " fmt "\n", ##__VA_ARGS__)
#define AFXDP_LOG_ERR(fmt, ...) fprintf(stderr, "[AFXDP ERROR] " fmt "\n", ##__VA_ARGS__)
%s
int main(int argc, char **argv) {
        uint16_t nfs = (uint16_t)atoi(argv[1]);
        (void)argc;
        for (uint16_t service = 1; service <= nfs; service++) {
                const char *path = onvm_child_binary(service, nfs, "/stock");
                printf("%%u=%%s\n", service, path ? path : "(null)");
        }
        return 0;
}
"""


@unittest.skipUnless(compiler(), "no C compiler")
class ManagerOverrideHelperTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        text = CONTROL.read_text(encoding="utf-8")
        start = text.index("/* BEGIN onvm_child_binary")
        end = text.index("/* END onvm_child_binary */")
        cls.tmp = tempfile.TemporaryDirectory()
        source = Path(cls.tmp.name) / "helper.c"
        cls.binary = Path(cls.tmp.name) / "helper"
        source.write_text(HELPER_DRIVER % text[start:end], encoding="utf-8")
        subprocess.run([compiler(), "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                        str(source), "-o", str(cls.binary)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_helper(self, spec, nfs=2):
        env = {key: value for key, value in os.environ.items()
               if key != "AFXDP_ONVM_NF_BINARIES"}
        if spec is not None:
            env["AFXDP_ONVM_NF_BINARIES"] = spec
        done = subprocess.run([str(self.binary), str(nfs)], env=env, check=True,
                              capture_output=True, text=True)
        lines = [line for line in done.stdout.splitlines() if "=" in line
                 and not line.startswith("[")]
        return dict(line.split("=", 1) for line in lines), done.stdout, done.stderr

    def test_unset_and_empty_keep_the_stock_forwarders(self):
        for spec in (None, ""):
            paths, stdout, stderr = self.run_helper(spec)
            self.assertEqual(paths, {"1": "/stock", "2": "/stock"})
            self.assertNotIn("override", stdout)
            self.assertEqual(stderr, "")

    def test_overrides(self):
        cases = {
            "1=/opt/a,2=/opt/b": {"1": "/opt/a", "2": "/opt/b"},
            "2=/opt/b,1=/opt/a": {"1": "/opt/a", "2": "/opt/b"},
            "2=/opt/b": {"1": "/stock", "2": "/opt/b"},
            "1=/opt/x=y": {"1": "/opt/x=y", "2": "/stock"},
        }
        for spec, expected in cases.items():
            paths, stdout, _ = self.run_helper(spec)
            self.assertEqual(paths, expected, spec)
            for service, path in expected.items():
                if path != "/stock":
                    self.assertIn(f"ONVM service {service} NF binary override: {path}", stdout)

    def test_invalid_lists_fail_every_service(self):
        for spec in ("1=opt/a", "0=/a", "3=/a", "1=/a,1=/b", "1=/a,", ",1=/a",
                     "1:/a", "x=/a", "1=", "+1=/a", " 1=/a", "1=/a,,2=/b",
                     "99999999999999999999=/a", "1=/" + "p" * 5000):
            paths, _, stderr = self.run_helper(spec)
            self.assertEqual(paths, {"1": "(null)", "2": "(null)"}, spec)
            self.assertIn("invalid AFXDP_ONVM_NF_BINARIES", stderr)

    def test_call_site_fails_startup_on_an_invalid_list(self):
        text = CONTROL.read_text(encoding="utf-8")
        self.assertRegex(text, r"onvm_child_binary\(\s*\(uint16_t\)\(i \+ 1\), ctl->expected_nfs,")
        self.assertRegex(text, r"if \(!path\)\s+return -EINVAL;")
        self.assertIn('"/examples/bridge/build/bridge"', text)
        self.assertIn('"/examples/simple_forward/build/simple_forward"', text)


class LauncherTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        shutil.copy(UPSTREAM / "onvm_nf_exec.sh", root / "onvm_nf_exec.sh")
        (root / "payload_scan/build").mkdir(parents=True)
        shutil.copy(UPSTREAM / "payload_scan/payload_scan.sh", root / "payload_scan")
        fake = root / "payload_scan/build/payload_scan"
        fake.write_text('#!/bin/sh\nfor a do printf "%s\\n" "$a"; done\n', encoding="utf-8")
        for path in (fake, root / "onvm_nf_exec.sh", root / "payload_scan/payload_scan.sh"):
            path.chmod(0o755)
        self.launcher = root / "payload_scan/payload_scan.sh"

    def tearDown(self):
        self.tmp.cleanup()

    MANAGER_ARGV = ["-l", "30", "-n", "4", "--proc-type=secondary", "--", "-r", "1",
                    "--", "-d", "2", "-p", "4294967295"]

    def launch(self, argv, args=None):
        env = {key: value for key, value in os.environ.items()
               if not key.startswith("AFXDP_ONVM_NF_ARGS_")}
        if args is not None:
            env["AFXDP_ONVM_NF_ARGS_1"] = args
        return subprocess.run([str(self.launcher), *argv], env=env,
                              capture_output=True, text=True)

    def test_appends_the_service_arguments(self):
        done = self.launch(self.MANAGER_ARGV, "-i -s E5-BLOCK *")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.splitlines(),
                         self.MANAGER_ARGV + ["-i", "-s", "E5-BLOCK", "*"])

    def test_without_arguments_the_argv_is_unchanged(self):
        done = self.launch(self.MANAGER_ARGV)
        self.assertEqual(done.stdout.splitlines(), self.MANAGER_ARGV)

    def test_requires_the_manager_service_id(self):
        for argv in (["-l", "1", "-r", "1", "--", "-p", "1"], ["--", "-r", "x"], [],
                     ["--", "-p", "1", "-r", "1"]):
            done = self.launch(argv, "-i")
            self.assertEqual(done.returncode, 126, argv)

    def test_vendored_launchers_are_executable(self):
        for relative in ("onvm_nf_exec.sh", "payload_scan/payload_scan.sh",
                         "aes_encrypt/aes_encrypt.sh", "nf_router/nf_router.sh"):
            mode = (UPSTREAM / relative).stat().st_mode
            self.assertTrue(mode & stat.S_IXUSR, relative)
        self.assertIn('"$here/build/aes_encrypt"',
                      (UPSTREAM / "aes_encrypt/aes_encrypt.sh").read_text(encoding="utf-8"))


class HarnessTest(unittest.TestCase):
    def test_combined_run_sh_parses(self):
        subprocess.run(["bash", "-n", str(ROOT / "bench/manager/combined/run.sh")],
                       check=True)

    def test_e5_settings_are_opt_in(self):
        text = (ROOT / "bench/manager/combined/run.sh").read_text(encoding="utf-8")
        block = text[text.index("if [[ $e5 == 1 ]]; then"):]
        block = block[:block.index("\nfi\n")]
        for line in text.splitlines():
            if "AFXDP_ONVM_NF_BINARIES" in line or "AFXDP_ONVM_NF_ARGS_" in line:
                self.assertIn(line, block)
        self.assertIn("e5=${BENCH_E5_REAL_NFS:-0}", text)


def sdk_ready() -> tuple[bool, str]:
    sdk = os.environ.get("RTE_SDK", str(ROOT / "dpdk"))
    target = os.environ.get("RTE_TARGET", "x86_64-native-linuxapp-gcc")
    if not (Path(sdk) / target / ".config").is_file():
        return False, "DPDK SDK not built"
    for library in ("onvm/onvm_nflib/build/lib/libonvm.a",
                    "onvm/lib/build/lib/libonvmhelper.a"):
        if not (ROOT / library).is_file():
            return False, f"run make build first ({library} missing)"
    return True, ""


class UpstreamBuildTest(unittest.TestCase):
    """Compile and link the unmodified NFs against this repository's ONVM
    library (runs in make test wherever the SDK is built)."""

    def test_upstream_examples_compile_and_link(self):
        ready, reason = sdk_ready()
        if not ready:
            self.skipTest(reason)
        env = dict(os.environ)
        env.setdefault("RTE_SDK", str(ROOT / "dpdk"))
        env.setdefault("RTE_TARGET", "x86_64-native-linuxapp-gcc")
        with tempfile.TemporaryDirectory() as tmp:
            for nf in ("payload_scan", "aes_encrypt", "nf_router"):
                out = Path(tmp) / nf
                done = subprocess.run(
                    ["make", "-C", str(UPSTREAM / nf), f"O={out}",
                     "CONFIG_RTE_LIBRTE_MLX5_PMD=n"],
                    env=env, capture_output=True, text=True)
                self.assertEqual(done.returncode, 0, done.stdout[-4000:] + done.stderr[-4000:])
                binaries = [path for path in (out / nf, out / "app" / nf) if path.is_file()]
                self.assertTrue(binaries, f"{nf} binary not produced in {out}")
                print(f"E5 upstream {nf}: compiled and linked against XPM ONVM library",
                      file=sys.stderr)
        for relative, digest in VENDORED_SHA256.items():
            self.assertEqual(hashlib.sha256((UPSTREAM / relative).read_bytes()).hexdigest(),
                             digest)


if __name__ == "__main__":
    unittest.main()
