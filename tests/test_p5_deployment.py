"""Local tests for the P5 deployment harness (no NIC, no root, no traffic)."""
import importlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for sub in ("bench/p5", "bench/paper", "bench/common", "bench/capacity", "bench/review",
            "bench/zerocopy", "bench/manager/combined", "bench/efficiency"):
    sys.path.insert(0, str(ROOT / sub))

import accounting  # noqa: E402
import concurrent_point  # noqa: E402
import e5_check  # noqa: E402
import e5_traffic  # noqa: E402
import p5_report as report  # noqa: E402
import sequencer  # noqa: E402


def generator_result(**overrides):
    result = dict(traffic_mode="ipv4-udp", offered_packets=1_000_000, received_packets=750_000,
                  warmup_offered_packets=200_000, warmup_received_packets=150_000,
                  blocked_offered_packets=250_000, warmup_blocked_offered_packets=50_000,
                  blocked_delivered_packets=0, warmup_blocked_delivered_packets=0, payload_mismatches=0)
    result.update(overrides)
    return result


def monitor(position, packets, overflow=0):
    return {"native_monitor": position, "packets": packets + 7, "ipv4_l4_packets": packets,
            "flow_packet_sum": packets - overflow, "table_overflow": overflow}


class E5AccountingTest(unittest.TestCase):
    def test_policy_drops_are_not_loss(self):
        out = accounting.e5_accounting(generator_result(), 300_000, [monitor(0, 900_000), monitor(1, 900_000)], 2)
        self.assertEqual(out["errors"], [])
        f = out["figures"]
        self.assertEqual(f["expected_packets"], 750_000)
        self.assertEqual(f["unintended_loss_packets"], 0)
        self.assertEqual(f["unintended_loss_pct"], 0)
        self.assertEqual(f["intentional_filtered_packets"], 250_000)
        self.assertEqual(f["intentional_filter_share_pct"], 25)
        self.assertEqual(f["whole_run"]["generator_missing"], 300_000)
        self.assertEqual(f["whole_run"]["unintended_loss_nf_reconciled"], 0)
        self.assertEqual(f["whole_run"]["nf_drops_minus_blocked_frames"], 0)

    def test_unintended_loss_on_expected_deliveries(self):
        result = generator_result(received_packets=742_500, warmup_received_packets=149_000)
        out = accounting.e5_accounting(result, 300_000, [monitor(0, 891_500), monitor(1, 891_500)], 2)
        f = out["figures"]
        self.assertEqual(f["unintended_loss_packets"], 7_500)
        self.assertAlmostEqual(f["unintended_loss_pct"], 1.0)   # 7.5k of 750k, not of 1M
        self.assertEqual(f["whole_run"]["unintended_loss_nf_reconciled"], 8_500)
        self.assertEqual(out["errors"], [])

    def test_discrepancies_are_reported(self):
        # 40 ambient non-IPv4 frames also dropped by payload_scan.
        out = accounting.e5_accounting(generator_result(), 300_040, [monitor(0, 900_000), monitor(1, 900_000)], 2)
        self.assertEqual(out["figures"]["whole_run"]["nf_drops_minus_blocked_frames"], 40)
        # Blocked frames lost before the filter: NF counted fewer drops.
        out = accounting.e5_accounting(generator_result(), 299_000, [monitor(0, 900_000), monitor(1, 900_000)], 2)
        self.assertEqual(out["figures"]["whole_run"]["nf_drops_minus_blocked_frames"], -1000)

    def test_failures(self):
        mons = [monitor(0, 900_000), monitor(1, 900_000)]
        errors = accounting.e5_accounting(generator_result(blocked_delivered_packets=1), 300_000, mons, 2)["errors"]
        self.assertTrue(any("policy failure" in e for e in errors))
        errors = accounting.e5_accounting(generator_result(payload_mismatches=3), 300_000, mons, 2)["errors"]
        self.assertTrue(any("ciphertext" in e for e in errors))
        errors = accounting.e5_accounting(generator_result(), None, mons, 2)["errors"]
        self.assertIn("payload_scan drop counter unavailable", errors)
        errors = accounting.e5_accounting(generator_result(), 300_000, mons[:1], 2)["errors"]
        self.assertTrue(any("every native stage" in e for e in errors))
        errors = accounting.e5_accounting(generator_result(), 300_000, [monitor(0, 10), monitor(1, 900_000)], 2)["errors"]
        self.assertTrue(any("fewer IPv4/UDP" in e for e in errors))
        errors = accounting.e5_accounting(generator_result(traffic_mode="benchmark-ethertype"), 300_000, mons, 2)["errors"]
        self.assertIn("generator was not in IPv4/UDP mode", errors)
        errors = accounting.e5_accounting(generator_result(received_packets=760_000), 300_000, mons, 2)["errors"]
        self.assertIn("more deliveries than expected deliveries", errors)

    def test_nf_summary_parsing(self):
        text = ("Search term: E5\n" "\x1b[2J\x1b[1;1HNF Activity summary\n----\nNF tag: payload_scan\n"
                "NF instance ID: 1\nNF service ID: 1\nNF dropped: 300040\nNF next: 0\n")
        self.assertEqual(accounting.nf_summary(text), {"tag": "payload_scan", "service": 1, "dropped": 300040})
        self.assertIsNone(accounting.nf_summary("no summary"))
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp)
            (raw / "onvm-parent-1-service-1-pid-9.stdout").write_text(text)
            (raw / "onvm-parent-1-service-2-pid-10.stdout").write_text(text.replace("payload_scan", "aes_encrypt"))
            self.assertEqual(accounting.payload_scan_drops(raw), (300040, []))
            (raw / "onvm-parent-1-service-1-pid-11.stdout").write_text(text)
            drops, errors = accounting.payload_scan_drops(raw)
            self.assertIsNone(drops)
            self.assertTrue(errors)

    @staticmethod
    def manager_records(text):
        """The manager.log record parse of bench/paper/measure_point.py."""
        records = []
        for line in text.splitlines():
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict):
                records.append(entry)
        return [r for r in records if "native_monitor" in r]

    def test_interleaved_monitor_records_still_fail(self):
        # q4-e5 manager.log: both native NF threads printed their teardown
        # records with several printf calls at once, so neither line parses.
        flow = '{"src":"198.18.0.18","dst":"0.0.0.1","proto":17,"sport":17300,"dport":32768,"packets":10186,"bytes":1263064}'
        head = ('{"native_monitor":%d,"nf_id":%d,"packets":427792,"bytes":53046357,"ipv4_l4_packets":427791,'
                '"other_packets":1,"flows":43,"table_overflow":0,"flow_packet_sum":427791,"top_flows":[')
        log = "\n".join([head % (0, 0) + head % (1, 1) + flow + "[AFXDP INFO] ONVM compatibility TX thread exiting",
                         "[AFXDP INFO] ONVM compatibility RX thread exiting", "," + flow + "]}",
                         "[AFXDP INFO] Native NF 0 thread exited", flow + "]}"])
        monitors = self.manager_records(log)
        self.assertEqual(monitors, [])
        result = generator_result(received_packets=209_993, warmup_received_packets=217_797,
                                  offered_packets=279_990, warmup_offered_packets=290_396,
                                  blocked_offered_packets=69_997, warmup_blocked_offered_packets=72_599)
        errors = accounting.e5_accounting(result, 142_597, monitors, 2)["errors"]
        self.assertEqual(errors, ["flow_monitor records do not cover every native stage"])
        # The same figures as whole lines pass: the check itself is right.
        whole = [json.loads(head % (i, i) + flow + "]}") for i in (0, 1)]
        self.assertEqual(accounting.e5_accounting(result, 142_597, whole, 2)["errors"], [])

    def test_native_flow_monitor_record_format(self):
        # The C record formatter (one buffer per stage, emitted with a single
        # locked write) yields one complete JSON line per stage.
        compiler = shutil.which("cc") or shutil.which("gcc")
        if not compiler:
            self.skipTest("no C compiler")
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "flow_monitor"
            subprocess.run([compiler, "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                            f"-I{ROOT / 'onvm/onvm_mgr/afxdp'}", str(ROOT / "tests/p5_units/flow_monitor.c"),
                            "-o", str(binary)], check=True)
            out = subprocess.run([str(binary)], env=dict(os.environ, FM_PRINT_RECORDS="1"),
                                 check=True, capture_output=True, text=True).stdout
        monitors = self.manager_records(out)
        self.assertEqual([m["native_monitor"] for m in monitors], [0, 1])
        self.assertEqual(len(monitors[0]["top_flows"]), 8)
        result = generator_result(offered_packets=5_000, received_packets=4_000, warmup_offered_packets=1_000,
                                  warmup_received_packets=800, blocked_offered_packets=1_000,
                                  warmup_blocked_offered_packets=200)
        self.assertEqual(accounting.e5_accounting(result, 1_200, monitors, 2)["errors"], [])


class E5TrafficTest(unittest.TestCase):
    def test_payload_classes(self):
        for size in (64, 128, 1024, 1518):
            p = e5_traffic.payloads(size, "E5-BLOCK")
            length = e5_check.payload_length(size)
            self.assertEqual({len(v) for v in p.values()}, {length})
            self.assertFalse(e5_check.payload_scan_drops(p["plain"], b"E5-BLOCK"))
            self.assertTrue(e5_check.payload_scan_drops(p["blocked"], b"E5-BLOCK"))
            keystream = e5_check.aes256_ctr_keystream(e5_check.UPSTREAM_AES_KEY, e5_check.UPSTREAM_AES_IV, length)
            self.assertEqual(bytes(a ^ b for a, b in zip(p["expected"], keystream)), p["plain"])
            self.assertEqual(p["plain"][-1], 0)

    def test_scan_depth_moves_the_first_nul(self):
        length = e5_check.payload_length(1518)
        whole = e5_traffic.payloads(1518, "E5-BLOCK", "nf_router")
        for depth in (64, 256, length - 1, length):
            p = e5_traffic.payloads(1518, "E5-BLOCK", "nf_router", depth)
            self.assertEqual({len(v) for v in p.values()}, {length})
            self.assertEqual((p["plain"].index(0), p["blocked"].index(0)), (depth - 1, depth - 1))
            self.assertEqual(p["expected"], p["plain"])
            self.assertTrue(e5_check.payload_scan_drops(p["blocked"], b"E5-BLOCK"))
        self.assertEqual(p, whole)
        for bad in (8, length + 1):
            with self.assertRaises(ValueError):
                e5_traffic.payloads(1518, "E5-BLOCK", "nf_router", bad)

    def test_blocked_flows(self):
        self.assertEqual(len(e5_traffic.parse_blocked(e5_traffic.DEFAULT_BLOCKED_FLOWS)), 14)
        for bad in ("", "1,1", "56", "-1", "a"):
            with self.assertRaises(ValueError):
                e5_traffic.parse_blocked(bad)

    def test_generator_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = e5_traffic.prepare_generator_files(Path(tmp), 1518, "E5-BLOCK")
            self.assertEqual(argv[0], "--ipv4-udp")
            self.assertEqual(Path(argv[argv.index("--payload") + 1]).stat().st_size, 1514 - 42)
            manifest = json.loads((Path(tmp) / "manifest.json").read_text())
            self.assertEqual(manifest["blocked_flows"], list(range(3, 56, 4)))
            with self.assertRaises(ValueError):
                e5_traffic.prepare_generator_files(Path(tmp) / "x", 64, "0123456789abcdef")  # filler-only


class ConcurrentPointTest(unittest.TestCase):
    config = {"GEN_AF_XDP_PCI": "0000:c1:00.0", "GEN_DPDK_PCI": "0000:c1:00.1"}
    macs = {"GEN_AF_XDP": "08:c0:eb:bf:ef:fa", "GEN_DPDK": "08:c0:eb:bf:ef:fb",
            "DUT_AF_XDP": "08:c0:eb:bf:ef:ca", "DUT_DPDK": "08:c0:eb:bf:ef:cb"}

    def test_layout(self):
        concurrent_point.check_layout(set(range(1, 23)))   # paired profile GEN_BENCH_CPUS=1-22
        with self.assertRaises(RuntimeError):
            concurrent_point.check_layout(set(range(1, 16)))
        self.assertEqual(concurrent_point.active_chains(None), ["native", "onvm"])
        self.assertEqual(concurrent_point.active_chains("onvm"), ["onvm"])
        with self.assertRaises(ValueError):
            concurrent_point.active_chains("all")

    def test_generator_commands_are_disjoint(self):
        commands = {chain: concurrent_point.generator_command(
            chain, self.config, self.macs, "/bin/gen", Path("/out") / chain, "/huge", f"p_{chain}",
            30, 5, 64, 1_000_000, 2, 56, [0, 0, 1536, 0]) for chain in ("native", "onvm")}
        native, onvm = commands["native"], commands["onvm"]
        self.assertEqual(native[native.index("--tx-device") + 1], "0000:c1:00.0")
        self.assertEqual(native[native.index("--rx-device") + 1], "0000:c1:00.0")
        self.assertEqual(onvm[onvm.index("--tx-device") + 1], "0000:c1:00.1")
        self.assertEqual(native[native.index("--final-source") + 1], self.macs["DUT_AF_XDP"])
        self.assertEqual(onvm[onvm.index("--source") + 1], self.macs["GEN_DPDK"])
        cpus = lambda argv: set(map(int, argv[argv.index("-l") + 1].split(",")))
        self.assertFalse(cpus(native) & cpus(onvm))
        self.assertNotEqual(native[native.index("--file-prefix") + 1], onvm[onvm.index("--file-prefix") + 1])
        self.assertEqual(native[native.index("--path") + 1], "3")
        self.assertEqual(onvm[onvm.index("--path") + 1], "7")

    def test_master_lcore_socket_gets_memory(self):
        # amma: node0 0-7, node1 8-15, node2 16-23, node3 24-31; masters 6 and 13.
        nodes = {cpu: cpu // 8 for cpu in range(32)}
        self.assertEqual(concurrent_point.socket_mem("native", 2, nodes), [64, 0, 1536, 0])
        self.assertEqual(concurrent_point.socket_mem("onvm", 2, nodes), [0, 64, 1536, 0])
        self.assertEqual(concurrent_point.hugepages_needed(["native", "onvm"], 2, nodes),
                         {0: 32, 1: 32, 2: 1792})
        self.assertEqual(concurrent_point.hugepages_needed(["onvm"], 2, nodes), {1: 32, 2: 1024})
        # A master already on the generator node needs nothing extra.
        self.assertEqual(concurrent_point.socket_mem("native", 0, nodes), [1536, 0, 0, 0])
        argv = concurrent_point.generator_command(
            "native", self.config, self.macs, "/bin/gen", Path("/out"), "/huge", "p", 30, 5, 64,
            1_000_000, 2, 56, concurrent_point.socket_mem("native", 2, nodes))
        self.assertIn("--socket-mem=64,0,1536,0", argv)
        master = int(argv[argv.index("--master-lcore") + 1])
        self.assertGreater(concurrent_point.socket_mem("native", 2, nodes)[nodes[master]], 0)

    def test_audits(self):
        records = [{"native_nf": 0, "rx_packets": 10, "tx_packets": 10, "benchmark_hop_failures": 0},
                   {"native_nf": 1, "rx_packets": 10, "tx_packets": 10, "benchmark_hop_failures": 0},
                   {"onvm_nf": 1, "rx_packets": 8, "tx_packets": 8}, {"onvm_nf": 2, "rx_packets": 8, "tx_packets": 8}]
        self.assertEqual(concurrent_point.chain_audit(records, "native", 10, 2), [])
        self.assertEqual(concurrent_point.chain_audit(records, "onvm", 8, 2), [])
        self.assertTrue(concurrent_point.chain_audit(records, "onvm", 9, 2))
        self.assertTrue(concurrent_point.chain_audit(records, "native", 10, 3))
        sockets = [{"port": p, "zero_copy": True, "invalid_frame_returns": 0} for p in ("port0", "port1")]
        frames = [{"frame_audit": True, "unaccounted": 0, "overcounted": 0, "tx_inflight": 0}]
        self.assertEqual(concurrent_point.manager_audit(sockets + frames, ("invalid_frame_returns",)), [])
        self.assertTrue(concurrent_point.manager_audit(sockets + frames + [{"crosschain_ready": True}],
                                                       ("invalid_frame_returns",)))
        self.assertTrue(concurrent_point.manager_audit(sockets[:1] + frames, ("invalid_frame_returns",)))
        rules = [{"xdp_pass_rules": True, "port": p, "count": 1, "rules": ["tcp:5201"]} for p in ("port0", "port1")]
        self.assertEqual(concurrent_point.manager_audit(sockets + frames + rules, ("invalid_frame_returns",)), [])


class SequencerTest(unittest.TestCase):
    def test_e3_plan(self):
        points = sequencer.plan_e3([64, 1518], {64: 4_000_000, 1518: 2_000_000}, {64: 3_000_000, 1518: 1_000_000})
        self.assertEqual(len(points), 2 * 2 * 5 * 3)
        self.assertEqual(len({sequencer.identity(p) for p in points}), len(points))
        group = [p for p in points if p["frame_size"] == 64 and p["load_fraction"] == 0.9 and p["repetition"] == 1]
        self.assertEqual({p["active"] for p in group}, {"native", "onvm", "both"})
        self.assertEqual({p["native_pps"] for p in group}, {3_600_000})
        self.assertEqual({p["onvm_pps"] for p in group}, {2_700_000})

    def test_e4_plan(self):
        points = sequencer.plan_e4("zero_copy_ipc_o2a", [64, 1518], {64: 2_000_000, 1518: 1_500_000})
        self.assertEqual(len(points), 5 * (1 + 2 * (1 + 2 * 2)))
        self.assertEqual(sum(p["case"] == "tcp_kernel_only" for p in points), 5)
        self.assertEqual(len({sequencer.identity(p) for p in points}), len(points))
        with self.assertRaises(ValueError):
            sequencer.plan_e4("combined_manager_native_only", [64], {64: 1})

    def test_iperf_window(self):
        server = {"intervals": [{"sum": {"start": i, "end": i + 1, "seconds": 1.0, "bytes": 1_250_000_000}}
                                for i in range(60)]}
        out = sequencer.iperf_window_goodput(server, 1000.0, 1010.3, 1040.3, margin=1.0)
        # Intervals fully inside [1011.3, 1039.3]: starts 12..38.
        self.assertEqual(out["intervals_used"], 27)
        self.assertAlmostEqual(out["goodput_gbps"], 10.0)
        self.assertEqual(out["first_interval"], (12, 13))
        self.assertIsNone(sequencer.iperf_window_goodput({"intervals": []}, 0, 1, 2)["goodput_gbps"])

    def test_measured_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self.assertIsNone(sequencer.measured_window(base))
            for name, start, end in (("generator-native", 100.0, 130.0), ("generator-onvm", 100.002, 130.001)):
                (base / name).mkdir()
                for file, stamp in (("start", start), ("measurement-complete", end)):
                    (base / name / file).touch()
                    os.utime(base / name / file, (stamp, stamp))
            start, end = sequencer.measured_window(base)
            self.assertAlmostEqual(start, 100.002, places=5)
            self.assertAlmostEqual(end, 130.0, places=5)

    def test_size_rates(self):
        self.assertEqual(sequencer.size_rates("64=3000000,1518=800000"), {64: 3_000_000, 1518: 800_000})


class ReportTest(unittest.TestCase):
    def test_e3_interference(self):
        loaded = []
        for rep, (alone, both) in enumerate(((3.0, 2.0), (3.1, 2.1), (2.9, 1.9)), 1):
            for active, rx in (("native", alone), ("both", both)):
                chains = {"native": {"rx_mpps": rx, "loss_pct": 0.0, "latency_p50_us": 5, "latency_p99_us": 9}}
                if active == "both":
                    chains["onvm"] = {"rx_mpps": 1.0, "loss_pct": 0.0, "latency_p50_us": 6, "latency_p99_us": 10}
                loaded.append(({"relative": f"r{rep}{active}", "returncode": 0,
                                "point": {"frame_size": 64, "load_fraction": 0.9, "active": active}},
                               {"errors": [], "chains": chains}))
        loaded.append(({"relative": "bad", "returncode": 1,
                        "point": {"frame_size": 64, "load_fraction": 0.9, "active": "both"}}, None))
        summary = report.summarize_e3(loaded)
        native = [r for r in summary["rows"] if r["chain"] == "native"][0]
        self.assertAlmostEqual(native["interference"]["rx_mpps"]["both_minus_alone"], -1.0)
        self.assertTrue(native["interference"]["rx_mpps"]["outside_alone_range"])
        self.assertFalse(native["interference"]["latency_p99_us"]["outside_alone_range"])
        self.assertEqual(summary["failed_points"], ["bad"])
        self.assertIn("| 64 | 0.9 | native |", report.markdown("e3", summary))

    def test_e4_tables(self):
        def rec(case, size, fraction, tcp, goodput=None):
            r = {"relative": case, "returncode": 0,
                 "point": {"case": case, "frame_size": size, "load_fraction": fraction, "tcp": tcp}}
            if goodput:
                r["tcp"] = {"goodput_gbps": goodput, "retransmits": 3, "intervals_used": 27}
            return r
        summary = {"errors": [], "rx_mpps": 2.0, "loss_pct": 0.0, "latency_p50_us": 5, "latency_p99_us": 9}
        loaded = [(rec("tcp_kernel_only", None, 0.0, True, 20.0), None),
                  (rec("xpm_alone", 64, 0.5, False), summary),
                  (rec("xpm_and_tcp", 64, 0.5, True, 12.0), dict(summary, rx_mpps=1.9))]
        out = report.summarize_e4(loaded)
        self.assertEqual(out["xpm_rows"][0]["xpm_and_tcp"]["rx_mpps"]["median"], 1.9)
        self.assertEqual({r["case"] for r in out["tcp_rows"]}, {"tcp_kernel_only", "xpm_and_tcp"})
        self.assertEqual(out["failed_points"], [])
        report.markdown("e4", out)


class HarnessWiringTest(unittest.TestCase):
    def test_frame_caps_accept_standard_mtu(self):
        for runner in ("bench/manager/crosschain/run.sh", "bench/manager/combined/run.sh"):
            text = (ROOT / runner).read_text()
            caps = re.findall(r"\$frame_size -le (\d+)", text)
            self.assertTrue(caps and all(int(c) == 1518 for c in caps), runner)
        import ndrpdr
        self.assertIn(1518, ndrpdr.SIZES)
        self.assertEqual(ndrpdr.DEFAULT_SIZES, (64, 128, 512, 1024))  # historical default unchanged
        self.assertNotIn("zero_copy_ipc_a2o", ndrpdr.DEFAULT_VARIANTS)

    def test_loss_pass_uses_expected_deliveries(self):
        import ndrpdr
        base = dict(correctness_pass=True, generator_rate_pass=True, cleanup_verified=True,
                    offered_packets=1000, received_packets=750)
        self.assertFalse(ndrpdr.loss_pass(base, 0.1))
        self.assertTrue(ndrpdr.loss_pass(dict(base, expected_packets=750), 0.0))
        self.assertFalse(ndrpdr.loss_pass(dict(base, expected_packets=760), 0.1))
        self.assertTrue(ndrpdr.loss_pass(dict(base, received_packets=1000), 0.0))

    def test_a2o_mirrors_o2a(self):
        import measure_point
        o2a, a2o = measure_point.VARIANTS["zero_copy_ipc_o2a"], measure_point.VARIANTS["zero_copy_ipc_a2o"]
        self.assertEqual((a2o[0], a2o[1]), (o2a[1], o2a[0]))        # generator ports swap
        self.assertEqual(a2o[2], "DUT_AF_XDP")
        self.assertEqual(a2o[5], o2a[5])
        import capacity_support
        for variant in ("zero_copy_ipc_a2o", "independent_concurrent", "e5_throughput_o2a"):
            self.assertEqual(capacity_support.steered_roles(variant), ["DUT_AF_XDP", "DUT_DPDK"])
        import run_point
        self.assertEqual(run_point.point_runners({})["zero_copy_ipc_a2o"], "manager/combined/run.sh")
        self.assertEqual(run_point.COMBINED_SELECTORS["zero_copy_ipc_a2o"], {"BENCH_ZERO_COPY_A2O": "1"})
        self.assertEqual(run_point.FLOW_MAC_BASES["zero_copy_ipc_a2o"], ("GEN_DPDK",))

    def test_generator_mode_arguments(self):
        import measure_point
        self.assertEqual(measure_point.generator_mode_arguments({}, "zero_copy_ipc_o2a", "/x", 64), [])
        self.assertEqual(measure_point.generator_mode_arguments({"BENCH_GEN_PROMISCUOUS": "rx"},
                                                                "zero_copy_ipc_o2a", "/x", 64),
                         ["--promiscuous", "rx"])
        with self.assertRaises(RuntimeError):
            measure_point.generator_mode_arguments({"BENCH_GEN_PROMISCUOUS": "on"}, "zero_copy_ipc_o2a", "/x", 64)
        with tempfile.TemporaryDirectory() as tmp:
            argv = measure_point.generator_mode_arguments({}, "e5_throughput_o2a", tmp, 128)
            self.assertIn("--ipv4-udp", argv)

    def test_a2o_zero_copy_audit(self):
        spec = importlib.util.spec_from_file_location("zerocopy_audit", ROOT / "bench/zerocopy/audit.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        audit_records = module.audit_records
        delivered = 100
        stages = ([{"native_nf": i, "rx_packets": delivered, "tx_packets": delivered,
                    "benchmark_packets": delivered, "benchmark_hop_failures": 0} for i in range(2)] +
                  [{"onvm_nf": i, "rx_packets": delivered, "tx_packets": delivered} for i in (1, 2)])
        sockets = [dict(port=p, zero_copy=True, invalid_frame_returns=0, duplicate_frame_returns=0,
                        wrong_slice_returns=0, illegal_frame_transitions=0, kernel_rx_invalid_descs=0,
                        kernel_tx_invalid_descs=0, unsupported_mbuf=0, copy_rx_packets=0, copy_tx_packets=0,
                        copy_rx_bytes=0, copy_tx_bytes=0) for p in ("port0", "port1")]
        frames = [dict(frame_audit=True, frames=65536, free=49152, kernel_fill=16384,
                       unaccounted=0, overcounted=0, tx_inflight=0)]
        cross = dict(crosschain_ready=True, mode="a2o", unsupported_mbuf=0, malformed_desc=0, wrong_owner_slice=0,
                     hop_guard_rejects=0, o2a_enqueued=0, o2a_dequeued=0, a2o_enqueued=delivered,
                     a2o_dequeued=delivered, a2o_depth=0, o2a_depth=0, handoff_mechanism="zero-copy",
                     handoff_copy_packets=0, handoff_copy_bytes=0, benchmark_handoff_copy_packets=0,
                     benchmark_handoff_copy_bytes=0, handoff_packets=delivered, handoff_zero_copy_packets=delivered,
                     benchmark_afxdp_to_dpdk_handoffs=delivered, benchmark_dpdk_to_afxdp_handoffs=0)
        os.environ.pop("BENCH_CROSSING_COPY", None)
        errors, _ = audit_records(stages + sockets + frames + [cross], "zero_copy_ipc_a2o", delivered)
        self.assertEqual(errors, [])
        errors, _ = audit_records(stages + sockets + frames + [dict(cross, mode="o2a")], "zero_copy_ipc_a2o", delivered)
        self.assertIn("zero-copy audit: IPC mode", errors)
        errors, _ = audit_records(stages + sockets + frames + [dict(cross, benchmark_afxdp_to_dpdk_handoffs=1)],
                                  "zero_copy_ipc_a2o", delivered)
        self.assertTrue(any("handoffs do not cover" in e for e in errors))
        errors, _ = audit_records(stages + sockets + frames + [dict(cross, o2a_enqueued=1)], "zero_copy_ipc_a2o", delivered)
        self.assertIn("zero-copy audit: IPC o2a_enqueued", errors)

    def test_mac_learning_bases(self):
        import dpu_mac_learning

        class Sock:
            sent = []
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def bind(self, a): pass
            def send(self, frame): Sock.sent.append(frame)

        config = {"GEN_AF_XDP": "ga", "GEN_DPDK": "gd", "DUT_AF_XDP": "da", "DUT_DPDK": "dd"}
        addresses = {"ga": "08:00:00:00:00:01", "gd": "08:00:00:00:00:02",
                     "da": "08:00:00:00:00:03", "dd": "08:00:00:00:00:04"}
        original = dpu_mac_learning.address
        dpu_mac_learning.address = lambda iface: addresses[iface]
        try:
            evidence = dpu_mac_learning.announce(config, opener=Sock, clock=lambda s: None,
                                                 base_roles=("GEN_DPDK",))
            source = Sock.sent[0][6:12]
            self.assertEqual(source.hex(), "0a000000c000")   # flow 0 of GEN_DPDK's MAC
            self.assertEqual(evidence["flow_mac_base"], addresses["gd"])
            Sock.sent.clear()
            evidence = dpu_mac_learning.announce(config, opener=Sock, clock=lambda s: None,
                                                 base_roles=("GEN_AF_XDP", "GEN_DPDK"))
            self.assertEqual(evidence["sent"]["ga"]["frames"], 2 * 3 * 56)
            with self.assertRaises(ValueError):
                dpu_mac_learning.announce(config, opener=Sock, clock=lambda s: None, base_roles=("DUT_DPDK",))
        finally:
            dpu_mac_learning.address = original

    def test_shell_syntax(self):
        for script in ("bench/manager/combined/run.sh", "bench/manager/crosschain/run.sh",
                       "bench/p5/coexist_net.sh", "bench/p5/point.sh"):
            subprocess.run(["bash", "-n", str(ROOT / script)], check=True)
        # The coexistence script refuses to change anything without root.
        if os.geteuid() != 0:
            with tempfile.TemporaryDirectory() as tmp:
                done = subprocess.run(["bash", str(ROOT / "bench/p5/coexist_net.sh"), "setup", "--pair", "dpdk",
                                       "--state", tmp], capture_output=True, text=True)
                self.assertEqual(done.returncode, 77)
            done = subprocess.run(["bash", str(ROOT / "bench/p5/point.sh"), "q", "zero_copy_ipc_a2o", "64",
                                   "56000", "5"], capture_output=True, text=True)
            self.assertEqual(done.returncode, 77)


MLX5_RULE = """2 RX rings available
Total 1 rules

Filter: 200
\tRule Type: TCP over IPv4
\tSrc IP addr: 0.0.0.0 mask: 255.255.255.255
\tDest IP addr: 10.77.0.1 mask: 0.0.0.0
\tTOS: 0x0 mask: 0xff
\tSrc port: 0 mask: 0xffff
\tDest port: 5201 mask: 0x0
\tAction: Direct to queue 1
"""


class FakeNic:
    """Enough of mlx5 + ethtool + /proc for tcp_queue setup/restore."""

    def __init__(self, fail_on=None):
        self.channels, self.ntuple, self.rss_configured = 1, "off", False
        self.indir = [0] * 128
        self.rules = {}
        self.affinity = {467: "26", 337: "23"}
        self.fail_on = fail_on
        self.log = []

    def default_indir(self):
        return [i % self.channels for i in range(128)]

    def text(self, argv):
        flag = argv[1]
        if flag == "-l":
            return (f"Pre-set maximums:\nCombined:\t32\nCurrent hardware settings:\n"
                    f"RX:\t\tn/a\nCombined:\t{self.channels}\n")
        if flag == "-k":
            return f"receive-hashing: on\nntuple-filters: {self.ntuple}\n"
        if flag == "-x":
            rows = [f"  {i:3d}:  " + " ".join(f"{v:5d}" for v in self.indir[i:i + 8])
                    for i in range(0, 128, 8)]
            return f"RX flow hash indirection table for x with {self.channels} RX ring(s):\n" + "\n".join(rows) + "\n"
        if flag == "-n":
            out = f"{self.channels} RX rings available\nTotal {len(self.rules)} rules\n\n"
            for loc, (ip, port, queue) in sorted(self.rules.items()):
                out += (f"Filter: {loc}\n\tRule Type: TCP over IPv4\n\tDest IP addr: {ip} mask: 0.0.0.0\n"
                        f"\tDest port: {port} mask: 0x0\n\tAction: Direct to queue {queue}\n\n")
            return out
        raise AssertionError(argv)

    def change(self, argv):
        argv = [str(a) for a in argv]
        self.log.append(argv)
        if self.fail_on and self.fail_on in argv:
            return 1, "injected failure"
        flag = argv[1]
        if flag == "-L":
            count = int(argv[4])
            if any(q >= count for _, _, q in self.rules.values()):
                return 1, "requested channel counts are too low for existing ntuple filters"
            self.channels = count
            if not self.rss_configured:
                self.indir = self.default_indir()
        elif flag == "-X":
            if argv[3] == "default":
                self.rss_configured, self.indir = False, self.default_indir()
            else:
                self.rss_configured, self.indir = True, [0] * 128
        elif flag == "-K":
            self.ntuple = argv[4]
        elif flag == "-N" and argv[3] == "delete":
            if int(argv[4]) not in self.rules:
                return 1, "no such rule"
            del self.rules[int(argv[4])]
        elif flag == "-N":
            if self.ntuple != "on":
                return 1, "ntuple off"
            fields = dict(zip(argv[5::2], argv[6::2]))
            self.rules[int(fields["loc"])] = (fields["dst-ip"], int(fields["dst-port"]), int(fields["action"]))
        else:
            raise AssertionError(argv)
        return 0, ""

    def run(self, argv):
        argv = [str(a) for a in argv]
        if argv[1] in ("-l", "-k", "-x") or argv[1:3] == ["-n", argv[2]] and len(argv) == 3:
            return self.text(argv)
        code, stderr = self.change(argv)
        if code:
            raise subprocess.CalledProcessError(code, argv, stderr=stderr)
        return ""

    def interrupts(self):
        return ("336:  0 0  IR-PCI-MSIX-0000:81:00.1    0-edge      mlx5_async0@pci:0000:81:00.1\n"
                "337:  9 0  IR-PCI-MSIX-0000:81:00.1    1-edge      mlx5_comp0@pci:0000:81:00.1\n"
                "467:  3 0  IR-PCI-MSIX-0000:81:00.1    2-edge      mlx5_comp1@pci:0000:81:00.1\n"
                "468:  3 0  IR-PCI-MSIX-0000:81:00.1    3-edge      mlx5_comp10@pci:0000:81:00.1\n")

    def install(self, module):
        saved = {name: getattr(module, name) for name in
                 ("run", "try_run", "interrupts", "irq_affinity", "set_irq_affinity", "iface_pci")}
        module.run = self.run
        module.try_run = self.change
        module.interrupts = self.interrupts
        module.irq_affinity = lambda irq: self.affinity[irq]
        module.set_irq_affinity = lambda irq, cpus: self.affinity.__setitem__(irq, str(cpus))
        module.iface_pci = lambda iface: "0000:81:00.1"
        return lambda: [setattr(module, k, v) for k, v in saved.items()]


class TcpQueueTest(unittest.TestCase):
    def setUp(self):
        import tcp_queue
        self.tq = tcp_queue

    def test_parsers(self):
        tq = self.tq
        self.assertEqual(tq.parse_channels("Pre-set maximums:\nCombined:\t32\nCurrent hardware settings:\n"
                                           "RX:\t\tn/a\nCombined:\t1\n"), 1)
        self.assertEqual(tq.parse_ntuple("ntuple-filters: off [fixed]\n"), "off")
        self.assertEqual(tq.parse_indirection("RX flow hash indirection table for x with 2 RX ring(s):\n"
                                              "    0:      0     1     0     1\n    4:      0     0     0     0\n"),
                         [0, 1, 0, 1, 0, 0, 0, 0])
        self.assertEqual(tq.rule_count("1 RX rings available\nTotal 0 rules\n"), 0)
        self.assertTrue(tq.rule_matches(MLX5_RULE, 200, 5201, 1, "10.77.0.1"))
        self.assertFalse(tq.rule_matches(MLX5_RULE, 200, 5201, 0, "10.77.0.1"))
        self.assertFalse(tq.rule_matches(MLX5_RULE, 201, 5201, 1, "10.77.0.1"))
        self.assertFalse(tq.rule_matches(MLX5_RULE.replace("5201", "52010"), 200, 5201, 1, "10.77.0.1"))
        nic = FakeNic()
        self.assertEqual(tq.comp_irq(nic.interrupts(), "0000:81:00.1", 1), 467)  # not comp10
        self.assertEqual(tq.comp_irq(nic.interrupts(), "0000:81:00.1", 0), 337)
        self.assertIsNone(tq.comp_irq(nic.interrupts(), "0000:81:00.0", 1))

    def test_setup_plan_argv(self):
        plan = dict(self.tq.setup_plan("enp129s0f1np1", 5201, "10.77.0.1", 200))
        self.assertEqual(list(plan), ["channels", "rss", "ntuple", "rule"])
        self.assertEqual(plan["channels"], ["ethtool", "-L", "enp129s0f1np1", "combined", "2"])
        self.assertEqual(plan["rss"], ["ethtool", "-X", "enp129s0f1np1", "equal", "1"])
        self.assertEqual(plan["rule"], ["ethtool", "-N", "enp129s0f1np1", "flow-type", "tcp4",
                                        "dst-ip", "10.77.0.1", "dst-port", "5201", "action", "1", "loc", "200"])
        # The rule port is the sequencer's iperf3 port; the location avoids capacity_support's 100..155.
        self.assertEqual(self.tq.DEFAULT_PORT, sequencer.TCP_PORT)
        self.assertEqual(self.tq.DEFAULT_DST_IP, sequencer.DUT_IP)
        self.assertFalse(100 <= self.tq.DEFAULT_LOC < 100 + 56)

    def test_setup_restore_roundtrip_and_idempotence(self):
        nic = FakeNic()
        undo = nic.install(self.tq)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                state = self.tq.setup("enp129s0f1np1", "0000:81:00.1", 23, tmp)
                self.assertEqual((nic.channels, nic.ntuple, set(nic.indir)), (2, "on", {0}))
                self.assertEqual(nic.rules, {200: ("10.77.0.1", 5201, 1)})
                self.assertEqual(nic.affinity[467], "23")
                self.assertEqual(state["original"]["irq_affinity"], "26")
                self.tq.verify(tmp)
                nic.affinity[467] = "26"          # irqbalance between points
                with self.assertRaises(RuntimeError):
                    self.tq.verify(tmp)
                self.tq.verify(tmp, check_irq=False)
                self.assertEqual(self.tq.reassert_irq(tmp), "26")
                self.tq.verify(tmp)
                restored = self.tq.restore(tmp)
                self.assertTrue(restored["restored"])
                self.assertEqual((nic.channels, nic.ntuple, nic.rules, nic.indir, nic.affinity[467]),
                                 (1, "off", {}, [0] * 128, "26"))
                changes = len(nic.log)
                self.assertTrue(self.tq.restore(tmp)["restored"])   # idempotent: no further changes
                self.assertEqual(len(nic.log), changes)
                with self.assertRaises(RuntimeError):
                    self.tq.verify(tmp)
                with self.assertRaises(RuntimeError):            # state kept: no second setup
                    self.tq.setup("enp129s0f1np1", "0000:81:00.1", 23, tmp)
        finally:
            undo()

    def test_failed_setup_restores_itself(self):
        nic = FakeNic(fail_on="flow-type")   # the n-tuple rule insertion fails
        undo = nic.install(self.tq)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(subprocess.CalledProcessError):
                    self.tq.setup("enp129s0f1np1", "0000:81:00.1", 23, tmp)
                self.assertEqual((nic.channels, nic.ntuple, nic.rules, nic.indir, nic.affinity[467]),
                                 (1, "off", {}, [0] * 128, "26"))
                recorded = json.loads((Path(tmp) / self.tq.STATE_NAME).read_text())
                self.assertEqual(recorded["steps"], ["channels", "rss", "ntuple", "rule"])
                self.assertTrue(recorded["restored"])
        finally:
            undo()

    def test_setup_refusals(self):
        nic = FakeNic()
        nic.rules[7] = ("10.0.0.1", 80, 0)
        undo = nic.install(self.tq)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                with self.assertRaisesRegex(RuntimeError, "existing n-tuple"):
                    self.tq.setup("enp129s0f1np1", "0000:81:00.1", 23, tmp)
                self.assertFalse((Path(tmp) / self.tq.STATE_NAME).exists())
                with self.assertRaisesRegex(RuntimeError, "management"):
                    self.tq.setup("enp68s0f0np0", "0000:81:00.1", 23, tmp)
        finally:
            undo()

    def test_restore_reports_unrestorable_state(self):
        state = {"queue": 1, "loc": 200, "original": {"channels": 1, "ntuple": "off", "indirection": [0] * 4,
                                                       "irq": 467, "irq_affinity": "26"}}
        good = {"channels": 1, "ntuple": "off", "rule_present": False, "indirection": [0] * 4,
                "irq": 467, "irq_affinity": "26"}
        self.assertEqual(self.tq.restore_errors(good, state), [])
        self.assertEqual(len(self.tq.restore_errors(dict(good, channels=2, rule_present=True), state)), 2)
        self.assertEqual(len(self.tq.restore_errors(dict(good, irq_affinity="23"), state)), 1)


class E4FixesTest(unittest.TestCase):
    def test_plan_baseline_generator_and_cases(self):
        points = sequencer.plan_e4("zero_copy_ipc_o2a", [64], {64: 3_650_000}, repetitions=3,
                                   baseline_generator_pps=sequencer.IDLE_PPS)
        baselines = [p for p in points if p["case"] == "tcp_kernel_only"]
        self.assertEqual(len(baselines), 3)
        self.assertTrue(all(p["generator_pps"] == 1000 and p["generator_frame_size"] == 64 and
                            p["generator_variant"] == "zero_copy_ipc_o2a" and p["variant"] is None
                            for p in baselines))
        check = sequencer.plan_e4("zero_copy_ipc_o2a", [64], {64: 3_650_000}, repetitions=3,
                                  baseline_generator_pps=1000, cases=["tcp_kernel_only", "tcp_xpm_idle"])
        self.assertEqual([p["case"] for p in check], ["tcp_kernel_only", "tcp_xpm_idle"] * 3)
        self.assertNotIn("generator_pps", sequencer.plan_e4("zero_copy_ipc_o2a", [64], {64: 1})[0])
        with self.assertRaises(ValueError):
            sequencer.plan_e4("zero_copy_ipc_o2a", [64], {64: 1}, cases=["bogus"])

    def test_window_retransmits(self):
        client = {"intervals": [{"sum": {"start": i, "end": i + 1, "seconds": 1.0, "bytes": 125_000_000,
                                         "retransmits": 1000 if i in (3, 50) else 2}} for i in range(60)],
                  "end": {"sum_sent": {"retransmits": 2112}}}
        server = {"intervals": [{"sum": {"start": i, "end": i + 1, "seconds": 1.0, "bytes": 125_000_000}}
                                for i in range(60)]}
        out = sequencer.iperf_window_sender(client, 1000.0, 1010.3, 1040.3, margin=1.0)
        # Attach (t=3) and detach (t=50) bursts lie outside the window: 27 intervals x 2.
        self.assertEqual((out["intervals_used"], out["retransmits"]), (27, 54))
        self.assertAlmostEqual(out["retransmits_per_s"], 2.0)
        self.assertAlmostEqual(out["sender_goodput_gbps"], 1.0)
        self.assertEqual(out["whole_run_retransmits"], 2112)
        tcp = sequencer.tcp_record(server, client, 1000.0, 1010.3, 1040.3)
        self.assertEqual((tcp["retransmits"], tcp["retransmits_whole_run"], tcp["retransmits_scope"]),
                         (54, 2112, "measured_window"))
        self.assertAlmostEqual(tcp["goodput_gbps"], 1.0)
        self.assertIsNone(sequencer.iperf_window_sender({"intervals": []}, 0, 1, 2)["retransmits"])
        del client["intervals"][20]["sum"]["retransmits"]
        self.assertIsNone(sequencer.iperf_window_sender(client, 1000.0, 1010.3, 1040.3, 1.0)["retransmits"])

    def test_channel_override_and_profile(self):
        self.assertIsNone(sequencer.channel_overrides(None))
        self.assertEqual(sequencer.channel_overrides({"iface": "enp129s0f1np1", "queue": 1}), "enp129s0f1np1=2")
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp) / "paired.env"
            profile.write_text("# x\nDUT_BENCH_CPUS=23-31\nGEN_BENCH_CPUS=1-22\n")
            cpus = sequencer.cpu_set(sequencer.profile_value(profile, "DUT_BENCH_CPUS"))
        self.assertIn(23, cpus)
        self.assertNotIn(0, cpus)
        self.assertEqual(sequencer.cpu_set("1-3,7"), {1, 2, 3, 7})

    def test_iperf_server_default_is_measured_cpu(self):
        text = (ROOT / "bench/p5/sequencer.py").read_text()
        self.assertRegex(text, r'"--iperf-server-cpu", type=int, default=23')

    def test_nic_sh_channel_override(self):
        text = (ROOT / "bench/common/nic.sh").read_text()
        function = re.search(r"^desired_channels\(\) \{.*?^\}", text, re.M | re.S).group(0)
        def desired(iface, overrides):
            env = dict(os.environ, BENCH_QUEUE_COUNT="1", BENCH_CHANNEL_OVERRIDES=overrides)
            return subprocess.run(["bash", "-c", function + '\ndesired_channels "$1"', "x", iface],
                                  env=env, capture_output=True, text=True)
        self.assertEqual(desired("enp129s0f1np1", "enp129s0f1np1=2").stdout.strip(), "2")
        self.assertEqual(desired("enp129s0f0np0", "enp129s0f1np1=2").stdout.strip(), "1")
        self.assertEqual(desired("enp129s0f0np0", "").stdout.strip(), "1")
        self.assertEqual(desired("x", "garbage").returncode, 64)

    def test_baseline_generator_argv_matches_measure_point(self):
        import baseline_generator
        config = {"GEN_BENCH_CPUS": "1-22", "BENCH_GEN_MASTER_CORE": "22", "GEN_DPDK_PCI": "0000:c1:00.1",
                  "GEN_AF_XDP_PCI": "0000:c1:00.0", "GEN_DPDK": "g1", "GEN_AF_XDP": "g0", "DUT_DPDK": "d1",
                  "BENCH_GEN_QUEUES": "10", "BENCH_GEN_FLOWS": "56"}
        real_read = Path.read_text
        macs = {"/sys/class/net/g0/address": "aa:00:00:00:00:00\n", "/sys/class/net/d1/address": "dd:00:00:00:00:01\n"}
        try:
            Path.read_text = lambda self, *a, **k: macs[str(self)] if str(self) in macs else real_read(self, *a, **k)
            argv = baseline_generator.generator_argv(config, "zero_copy_ipc_o2a", "/bin/gen", 64, 1000, 42, 5,
                                                     "/r/generator", "/r/state/hugetlbfs", "pfx",
                                                     ["--promiscuous", "rx"])
        finally:
            Path.read_text = real_read
        flags = dict(zip(argv[argv.index("--") + 1::2], argv[argv.index("--") + 2::2]))
        self.assertEqual(argv[:9], ["taskset", "-c", "1-22", "/bin/gen", "-l", "1-22", "-n", "4", "--master-lcore"])
        self.assertEqual(argv[9], "22")
        self.assertEqual(argv.count("-w"), 2)
        self.assertEqual(flags["--tx-device"], "0000:c1:00.1")    # generator port of the TCP macvlan
        self.assertEqual(flags["--rx-device"], "0000:c1:00.0")
        self.assertEqual(flags["--destination"], "dd:00:00:00:00:01")
        self.assertEqual((flags["--rate-pps"], flags["--frame-size"], flags["--queues"], flags["--flows"],
                          flags["--promiscuous"], flags["--hops"], flags["--path"]),
                         ("1000", "64", "10", "56", "rx", "4", "4"))
        # Same options as measure_point.py's capacity command.
        source = (ROOT / "bench/paper/measure_point.py").read_text()
        for option in ("--tx-device", "--rx-device", "--source", "--destination", "--final-source",
                       "--duration", "--warmup", "--frame-size", "--rate-pps", "--path", "--final-path",
                       "--hops", "--queues", "--flows", "--socket-mem=0,0,4096,0"):
            self.assertIn(option, source)
            self.assertIn(option, argv if option.startswith("--socket") else flags)

    def test_e4_report_window_and_legacy_retransmits(self):
        def rec(case, tcp):
            return ({"relative": case, "returncode": 0, "tcp": tcp,
                     "point": {"case": case, "frame_size": None, "load_fraction": 0.0, "tcp": True}}, None)
        new = {"goodput_gbps": 6.9, "retransmits": 54, "retransmits_scope": "measured_window",
               "retransmits_whole_run": 2112, "retransmits_per_s": 2.0, "intervals_used": 27}
        legacy = {"goodput_gbps": 6.9, "retransmits": 1028, "intervals_used": 27}
        out = report.summarize_e4([rec("tcp_kernel_only", new), rec("tcp_kernel_only", legacy)])
        row = out["tcp_rows"][0]
        self.assertEqual(row["retransmits"]["n"], 1)
        self.assertEqual(row["retransmits"]["median"], 54)
        self.assertEqual(row["retransmits_whole_run"]["n"], 2)
        self.assertIn("retransmits (whole run)", report.markdown("e4", out))


if __name__ == "__main__":
    unittest.main()
