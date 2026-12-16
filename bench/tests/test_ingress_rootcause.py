#!/usr/bin/env python3
"""Synthetic-series tests for bench/analysis/ingress_rootcause.py and
bench/common/nic_series.py (no NIC, no root)."""
from __future__ import annotations

import csv
import gzip
import io
import json
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bench/analysis"))
sys.path.insert(0, str(ROOT / "bench/common"))
import ingress_rootcause as rc  # noqa: E402
import nic_series  # noqa: E402

MS = 1_000_000
SLICE = 32768
FILL = 8192


def series_columns() -> list[str]:
    """The manager's CSV header, read from the C source so the analysis and
    the sampler cannot drift apart silently."""
    source = (ROOT / "onvm/onvm_mgr/afxdp/onvm_afxdp_ingress_prof.c").read_text()
    block = re.search(r"series_columns =\s*((?:\s*\"[^\"]*\")+);", source).group(1)
    text = "".join(re.findall(r"\"([^\"]*)\"", block)).replace("\\n", "")
    return text.split(",")


class Scenario:
    """1 ms manager samples, 100 ms NIC samples, chosen states per interval."""

    def __init__(self, intervals=12):
        self.intervals = intervals
        self.state = {}    # interval index -> dict of overrides
        self.drops = {}    # interval index -> rx_out_of_buffer increment

    def at(self, k, drops, **state):
        self.state[k] = state
        self.drops[k] = drops
        return self

    def manager_rows(self):
        cumulative = dict(rx_packets=0, xdp_rx_fill_ring_empty_descs=0,
                          refill_short_pool=0, allocator_exhausted=0,
                          xdp_rx_ring_full=0, rx_batches=0, rx_limited=0)
        rows = []
        for tick in range(self.intervals * 100):
            k = tick // 100 + 1            # interval k spans [(k-1)*100, k*100) ms
            s = dict(free=20000, fill_occ=2000, rx_occ=16, debt=0, rate=3000,
                     fill_empty=0, short_pool=0)
            s.update(self.state.get(k, {}))
            cumulative["rx_packets"] += s["rate"]
            cumulative["xdp_rx_fill_ring_empty_descs"] += s["fill_empty"]
            cumulative["refill_short_pool"] += s["short_pool"]
            cumulative["rx_batches"] += 10
            fill_cons = 1000 * tick
            rx_cons = 777 * tick
            row = {c: 0 for c in series_columns()}
            row.update(tick=tick, mono_ns=tick * MS, tsc=tick * 3_000_000,
                       socket="port1", slice_frames=SLICE, free_frames=s["free"],
                       fill_prod=(fill_cons + s["fill_occ"]) % rc.U32,
                       fill_cons=fill_cons % rc.U32,
                       rx_prod=(rx_cons + s["rx_occ"]) % rc.U32, rx_cons=rx_cons,
                       refill_debt=s["debt"], xdp_ok=1, **cumulative)
            rows.append(row)
            other = dict(row, socket="port0", free_frames=0)  # must be ignored
            rows.append(other)
        return rows

    def nic_lines(self, iface="ens1"):
        lines = [json.dumps({"kind": "header", "interval_ms": 100})]
        oob = packets = alloc_err = 0
        for seq in range(self.intervals + 1):
            if seq:
                oob += self.drops.get(seq, 0)
                packets += 300_000
                alloc_err += self.state.get(seq, {}).get("driver_alloc_err", 0)
            lines.append(json.dumps({
                "kind": "sample", "seq": seq, "iface": iface,
                "t_mono_start_ns": seq * 100 * MS, "t_mono_end_ns": seq * 100 * MS + 2 * MS,
                "t_real_ns": 0,
                "counters": {"rx_out_of_buffer": oob, "rx_packets_phy": packets,
                             "rx0_xsk_buff_alloc_err": alloc_err, "ch0_poll": seq * 50}}))
            lines.append(json.dumps({"kind": "sample", "seq": seq, "iface": "other",
                                     "t_mono_start_ns": 0, "t_mono_end_ns": 0,
                                     "counters": {"rx_out_of_buffer": 10 ** 9 * seq}}))
        return lines

    def write(self, raw: Path, compress=False, profile=None):
        raw.mkdir(parents=True, exist_ok=True)
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=series_columns())
        writer.writeheader()
        writer.writerows(self.manager_rows())
        if compress:
            with gzip.open(raw / "ingress-series.csv.gz", "wt") as stream:
                stream.write(buffer.getvalue())
        else:
            (raw / "ingress-series.csv").write_text(buffer.getvalue())
        (raw / "nic-series.jsonl").write_text("\n".join(self.nic_lines()) + "\n")
        if profile:
            (raw / "ingress-profile.json").write_text(json.dumps(profile))


def run(raw, **limits):
    merged = dict(rc.DEFAULTS)
    merged.update(limits)
    return rc.analyze(raw, "ens1", "port1", merged)


def by_seq(result):
    return {r["seq"]: r for r in result["records"]}


class ClassificationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.raw = Path(self.tmp.name) / "run/raw"

    def tearDown(self):
        self.tmp.cleanup()

    def test_window_and_brackets_preserve_inclusive_edges(self):
        rows = [dict(mono_ns=ts, rx_packets=i) for i, ts in enumerate((10, 20, 20, 30, 40))]
        self.assertEqual(rc.window_rows(rows, 20, 30), rows[1:4])
        self.assertEqual(rc.bracket_rows(rows, 20, 30), (rows[2], rows[3]))
        self.assertEqual(rc.bracket_rows(rows, 0, 50), (rows[0], rows[-1]))
        self.assertEqual(rc.bracket_rows([], 0, 50), ({}, {}))

    def test_each_hypothesis(self):
        (Scenario()
         .at(2, 100, free=0, short_pool=1)          # pool empty
         .at(4, 50, fill_occ=8)                     # frames free, Fill empty
         .at(6, 30)                                 # everything available
         .at(8, 20, fill_empty=1)                   # socket fill-empty events
         .at(10, 10, driver_alloc_err=5)            # mlx5 xsk alloc errors
         .write(self.raw))
        result = run(self.raw)
        records = by_seq(result)
        self.assertEqual(records[2]["class"], "umem_exhaustion")
        self.assertEqual(records[4]["class"], "fill_starvation")
        self.assertEqual(records[6]["class"], "kernel_servicing")
        self.assertEqual(records[8]["class"], "fill_starvation")
        self.assertEqual(records[10]["class"], "fill_starvation")
        self.assertNotIn("class", records[3])
        self.assertEqual(result["loss_intervals"], 5)
        self.assertEqual(result["rx_out_of_buffer_total"], 210)
        totals = result["class_totals"]
        self.assertEqual(totals["umem_exhaustion"], {"intervals": 1, "drops": 100})
        self.assertEqual(totals["fill_starvation"], {"intervals": 3, "drops": 80})
        self.assertEqual(totals["kernel_servicing"], {"intervals": 1, "drops": 30})
        comparison = result["loss_vs_no_loss"]["free_min"]
        self.assertEqual(comparison["no_loss_median"], 20000)
        # the other socket's rows and the other interface never leak in
        self.assertEqual(result["manager_samples"], 1200)

    def test_flags(self):
        (Scenario()
         .at(3, 40, debt=4000)                       # refill lag, frames free
         .at(5, 40, rx_occ=6000)                     # RX ring backed up
         .at(7, 40, free=4000)                       # 88% of slice held
         .at(9, 40, rate=30000)                      # 10x arrival in-window
         .write(self.raw))
        records = by_seq(run(self.raw))
        self.assertIn("refill_lag", records[3]["flags"])
        self.assertIn("rx_backlog", records[5]["flags"])
        self.assertIn("delayed_return", records[7]["flags"])
        self.assertEqual(records[7]["class"], "kernel_servicing")  # 4000 > free_low
        self.assertIn("burst", records[9]["flags"])
        for seq in (3, 5, 9):
            self.assertNotIn("delayed_return", records[seq]["flags"])

    def test_window_is_a_superset(self):
        # interval 4's window ends 2 ms into interval 5, where the pool is
        # empty: the superset window must see it (conservative alignment).
        Scenario().at(4, 10).at(5, 0, free=0).write(self.raw)
        self.assertEqual(by_seq(run(self.raw))[4]["class"], "umem_exhaustion")

    def test_unobserved_and_gzip(self):
        scenario = Scenario(intervals=4).at(2, 10)
        scenario.write(self.raw, compress=True)
        # NIC samples beyond the manager series: no samples in the window
        lines = scenario.nic_lines()
        extra = json.loads(lines[-2])
        for seq in (5, 6):
            extra = dict(extra, seq=seq, t_mono_start_ns=seq * 1000 * MS,
                         t_mono_end_ns=seq * 1000 * MS + MS,
                         counters=dict(extra["counters"],
                                       rx_out_of_buffer=extra["counters"]["rx_out_of_buffer"] + seq))
            lines.append(json.dumps(extra))
        (self.raw / "nic-series.jsonl").write_text("\n".join(lines) + "\n")
        records = by_seq(run(self.raw))
        self.assertEqual(records[2]["class"], "kernel_servicing")
        self.assertEqual(records[6]["class"], "unobserved")

    def test_ring_wrap(self):
        self.assertEqual(rc.ring_occupancy(5, rc.U32 - 3), 8)
        self.assertEqual(rc.ring_occupancy(10, 10), 0)

    def test_profile_summaries(self):
        tsc_hz = 1e9   # 1 cycle = 1 ns
        profile = {"config": {"fill_ring": FILL, "rx_ring": 8192},
                   "clocks": {"tsc_hz_measured": tsc_hz},
                   "sockets": {"port1": {
                       "residence": {"stamped": 100, "returned": 90, "overwritten": 10,
                                     "cycles_hist": {"bins": [[11, 1024, 2047, 50],
                                                              [13, 4096, 8191, 40]]}},
                       "refill": {"calls": 5, "posted": 9, "debt_open_cycles_hist": {}}}}}
        Scenario(intervals=3).at(2, 1).write(self.raw, profile=profile)
        result = run(self.raw)
        residence = result["residence"]
        self.assertAlmostEqual(residence["observed_fraction"], 0.9)
        self.assertEqual(residence["percentiles"]["p50"], {"low_ns": 1024, "high_ns": 2048})
        self.assertEqual(residence["percentiles"]["p90"]["low_ns"], 4096)
        self.assertNotIn("debt_open_cycles_hist", result["refill"])
        littles = result["littles_law"]
        self.assertAlmostEqual(littles["rx_pps"], 3_000_000, delta=1)
        self.assertAlmostEqual(littles["mean_residence_ns"], (SLICE - 20000) / 3e6 * 1e9, delta=1)

    def test_missing_inputs(self):
        self.raw.mkdir(parents=True)
        with self.assertRaises(FileNotFoundError):
            run(self.raw)

    def test_cli(self):
        Scenario(intervals=3).at(2, 7).write(self.raw)
        out = Path(self.tmp.name) / "out.json"
        self.assertEqual(rc.main([str(self.raw.parent), "--iface", "ens1",
                                  "--output", str(out), "--free-low", "10"]), 0)
        result = json.loads(out.read_text())
        self.assertEqual(result["limits"]["free_low"], 10)
        self.assertEqual(result["class_totals"]["kernel_servicing"]["drops"], 7)


ETHTOOL = """NIC statistics:
     rx_packets: 10
     rx_out_of_buffer: 3
     rx_packets_phy: 12
     rx0_packets: 9
     rx0_xsk_buff_alloc_err: 1
     rx1_packets: 4
     rx10_packets: 4
     ch0_poll: 77
     ch1_poll: 5
     tx_bytes: 99
     rx_weird: n/a
"""


class NicSeriesTest(unittest.TestCase):
    def test_parse(self):
        stats = nic_series.parse_ethtool_stats(ETHTOOL)
        self.assertEqual(stats["rx_out_of_buffer"], 3)
        self.assertNotIn("rx_weird", stats)

    def test_selector_keeps_queue_zero_only(self):
        select = nic_series.build_selector(nic_series.DEFAULT_REGEX, [0], False)
        kept = {n for n in nic_series.parse_ethtool_stats(ETHTOOL) if select(n)}
        self.assertEqual(kept, {"rx_packets", "rx_out_of_buffer", "rx_packets_phy",
                                "rx0_packets", "rx0_xsk_buff_alloc_err", "ch0_poll"})
        select = nic_series.build_selector(nic_series.DEFAULT_REGEX, [1], False)
        self.assertTrue(select("rx1_packets"))
        self.assertFalse(select("rx10_packets"))

    def test_procfs_parsers(self):
        softirqs = "    CPU0 CPU1\n  NET_TX: 1 2\n  NET_RX: 30 40\n   TIMER: 5 6\n"
        self.assertEqual(nic_series.parse_softirqs(softirqs),
                         {"NET_TX": [1, 2], "NET_RX": [30, 40]})
        stat = "cpu 1 2 3\ncpu0 1 1 1\ncpu1 2 2 2\ncpu23 9 9 9\nintr 5\n"
        self.assertEqual(nic_series.parse_proc_stat(stat, {1, 23}),
                         {"cpu1": [2, 2, 2], "cpu23": [9, 9, 9]})
        self.assertEqual(nic_series.parse_cpus("23-25,31"), {23, 24, 25, 31})

    def test_run_writes_aligned_records(self):
        clock = {"t": 0}

        def mono():
            clock["t"] += 1000
            return clock["t"]
        args = nic_series.parse_args(["--output", "unused", "--interval-ms", "1",
                                      "--duration", "1", "--cpus", "0", "ens1"])
        procfs = {"/proc/softirqs": "CPU0\nNET_RX: 3\n", "/proc/stat": "cpu0 1 2\n"}
        sampler = nic_series.Sampler(args, runner=lambda iface: ETHTOOL,
                                     reader=lambda path: procfs[path],
                                     clock={"mono": mono, "real": lambda: 42})
        samples = []
        sampler.sleep = lambda seconds: (samples.append(seconds),
                                         setattr(sampler, "stop", len(samples) >= 3))
        out = io.StringIO()
        self.assertEqual(sampler.run(out), 0)
        records = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(records[0]["kind"], "header")
        self.assertEqual(records[0]["full_first"]["ens1"]["tx_bytes"], 99)
        data = [r for r in records if r["kind"] == "sample"]
        self.assertEqual(len(data), 3)
        self.assertLess(data[0]["t_mono_start_ns"], data[0]["t_mono_end_ns"])
        self.assertNotIn("tx_bytes", data[0]["counters"])
        kernel = [r for r in records if r["kind"] == "kernel"]
        self.assertEqual(kernel[0]["softirqs"]["NET_RX"], [3])
        self.assertEqual(records[-1]["kind"], "footer")
        self.assertEqual(records[-1]["samples"], 3)

    def test_ethtool_failure_is_recorded(self):
        args = nic_series.parse_args(["--output", "x", "--duration", "1", "ens1"])

        def fail(_iface):
            raise RuntimeError("no such device")
        sampler = nic_series.Sampler(args, runner=fail)
        sampler.sleep = lambda seconds: setattr(sampler, "stop", True)
        out = io.StringIO()
        sampler.run(out)
        records = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertIn("error", records[0]["full_first"]["ens1"])
        self.assertEqual(records[1]["kind"], "error")
        self.assertEqual(records[-1]["errors"], 1)


class MeasurePointHooksTest(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(ROOT / "bench/paper"))
        # measure_point imports collect (efficiency) and metadata at import
        # time; both are pure stdlib modules in this repository.
        import measure_point
        self.mp = measure_point

    def test_nic_series_is_opt_in(self):
        config = {"DUT_BENCH_CPUS": "23-31", "DUT_AF_XDP": "p0", "DUT_DPDK": "p1"}
        self.assertIsNone(self.mp.nic_series_command({}, "/r", config))
        command = self.mp.nic_series_command({"BENCH_NIC_SERIES": "1"}, "/r", config)
        self.assertIn("--interval-ms", command)
        self.assertEqual(command[-2:], ["p0", "p1"])
        with self.assertRaises(RuntimeError):
            self.mp.nic_series_command({"BENCH_NIC_SERIES": "1",
                                        "BENCH_NIC_SERIES_INTERVAL_MS": "5"}, "/r", config)

    def test_run_point_detects_ingress_build(self):
        import run_point
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "mgr"
            binary.write_bytes(b"\0AFXDP_PROFILE_INGRESS=1\0AFXDP_PROFILE_DEMAND=1\0")
            env = {"BENCH_MANAGER_BINARY": str(binary)}
            self.assertTrue(run_point.manager_binary_profiled(
                env, "zero_copy_ipc_o2a", run_point.INGRESS_MARKER))
            self.assertTrue(run_point.manager_binary_profiled(env, "zero_copy_ipc_o2a"))
            self.assertFalse(run_point.manager_binary_profiled(
                env, "xdp_tx", run_point.INGRESS_MARKER))
            binary.write_bytes(b"\0AFXDP_PROFILE_DEMAND=1\0")
            self.assertFalse(run_point.manager_binary_profiled(
                env, "zero_copy_ipc_o2a", run_point.INGRESS_MARKER))

    def test_compress_ingress_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp)
            self.assertEqual(self.mp.compress_ingress_profile(raw), {})
            (raw / "ingress-series.csv").write_text("a,b\n1,2\n")
            (raw / "ingress-profile.json").write_text("{}")
            files = self.mp.compress_ingress_profile(raw)
            self.assertEqual(set(files), {"ingress-series.csv.gz", "ingress-profile.json"})
            self.assertFalse((raw / "ingress-series.csv").exists())
            with gzip.open(raw / "ingress-series.csv.gz", "rt") as stream:
                self.assertEqual(stream.read(), "a,b\n1,2\n")


if __name__ == "__main__":
    unittest.main()
