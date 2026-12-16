#!/usr/bin/env python3
"""Offline tests of the P2 campaign driver and summary (no root, no NIC)."""
from __future__ import annotations

import csv
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "bench/tests"))
import summarize  # noqa: E402
import sweep  # noqa: E402
from test_ingress_rootcause import Scenario  # noqa: E402


class PlanTest(unittest.TestCase):
    def test_phase_a(self):
        points = sweep.plan_phase("A", {"combined_manager_native_only": {"64": [4.5]}})
        o2a = [p for p in points if p["variant"] == "zero_copy_ipc_o2a"]
        self.assertEqual(len(o2a), 3 * sum(len(r) for r in sweep.O2A_GRID.values()))
        native64 = {p["offered_pps"] for p in points
                    if p["variant"] == "combined_manager_native_only" and p["frame_size"] == 64}
        self.assertIn(4_500_000, native64)
        self.assertTrue(all(p["build"] == "ingress" for p in points))
        dirs = {str(sweep.point_dir(Path("/o"), p)) for p in points}
        self.assertEqual(len(dirs), len(points))   # every point has its own directory

    def test_phase_b_interleaves_builds(self):
        points = sweep.plan_phase("B")
        first = points[:4]
        self.assertEqual([p["block"] for p in first],
                         ["B-default", "B-ingress", "B-ingress-period0", "B-ingress-period10000"])
        self.assertEqual(len({p["offered_pps"] for p in first}), 1)
        self.assertEqual(len(points), 3 * 5 * 2 * 4)

    def test_pilot_isolates_inline_sampler_and_nic_poll_costs(self):
        points = sweep.plan_phase("pilot")
        labels = [p["block"] for p in points[:4]]
        self.assertEqual(labels, ["pilot-release", "pilot-inline", "pilot-sampler", "pilot-sampler-nic"])
        self.assertEqual([p["block"] for p in points[4:]], labels[::-1])
        self.assertEqual({(p["variant"], p["frame_size"], p["offered_pps"]) for p in points},
                         {("zero_copy_ipc_o2a", 64, 2_950_000)})
        envs = [sweep.point_environment(p, Path("/in"), Path("/bin"), {}) for p in points[:4]]
        self.assertEqual([env["BENCH_NIC_SERIES"] for env in envs], ["0", "0", "0", "1"])
        self.assertEqual([env.get("AFXDP_PROFILE_INGRESS_PERIOD_US") for env in envs],
                         [None, "0", None, None])

    def test_pilot_checks_loss_and_expected_artifacts(self):
        point = sweep.plan_phase("pilot")[3]
        env = sweep.point_environment(point, Path("/in"), Path("/bin"), {})
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            raw = directory / "raw"
            raw.mkdir()
            (directory / "point.json").write_text(json.dumps(
                {"generator_rate_pass": True, "loss_pct": 0.01}))
            self.assertEqual(len(sweep.pilot_errors(directory, point, env)), 4)
            for name in ("ingress-series.csv.gz", "ingress-threads.csv.gz", "nic-series.jsonl"):
                (raw / name).touch()
            (raw / "ingress-profile.json").write_text('{"sampler":{"ticks":0}}')
            self.assertEqual(len(sweep.pilot_errors(directory, point, env)), 1)
            (raw / "ingress-profile.json").write_text('{"sampler":{"ticks":200}}')
            self.assertEqual(sweep.pilot_errors(directory, point, env), [])
            (directory / "point.json").write_text(json.dumps(
                {"generator_rate_pass": True, "loss_pct": 0.11}))
            self.assertEqual(len(sweep.pilot_errors(directory, point, env)), 1)

    def test_phase_c_needs_knees_and_marks_manual_steps(self):
        with self.assertRaises(ValueError):
            sweep.plan_phase("C")
        points = sweep.plan_phase("C", {"zero_copy_ipc_o2a": {"64": 3.7, "1024": 3.6}})
        self.assertEqual(len(points), len(sweep.INTERVENTIONS) * 2 * 3 * 3)
        rq = [p for p in points if p["block"] == "C-I4-rq-half"]
        self.assertTrue(rq and all(p["manual"] for p in rq))
        self.assertEqual({p["offered_pps"] for p in points if p["frame_size"] == 64},
                         {3_600_000, 3_700_000, 3_800_000})
        for p in points:
            self.assertIn(p["build"], sweep.BUILD_FLAGS)

    def test_environment(self):
        p = sweep.point("C-I5", "zero_copy_ipc_o2a", 64, 3.7, 1, "ingress",
                        {"BENCH_DUT_DPDK_IRQ_CPU": "PORT1_RX_CORE"})
        env = sweep.point_environment(p, Path("/in"), Path("/bin"), {"PORT1_RX_CORE": "28"})
        self.assertEqual(env["BENCH_DUT_DPDK_IRQ_CPU"], "28")
        self.assertEqual(env["BENCH_NIC_SERIES"], "1")
        self.assertEqual(env["BENCH_PAIRED_IRQ_CPU"], "23")
        self.assertEqual(env["BENCH_MANAGER_BINARY"], "/bin/onvm_mgr_combined.ingress")
        self.assertTrue(env["BENCH_CONFIG"].endswith("paired.env"))
        native = sweep.point("A", "combined_manager_native_only", 64, 3.0, 1, "default")
        env = sweep.point_environment(native, Path("/in"), Path("/bin"), {})
        self.assertNotIn("BENCH_PAIRED_IRQ_CPU", env)
        self.assertTrue(env["BENCH_CONFIG"].endswith("standalone.env"))

    def run_driver(self, points, *extra):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "points.json"
            path.write_text(json.dumps(points))
            out = io.StringIO()
            with redirect_stdout(out):
                status = sweep.main(["run", "--points", str(path), "--inputs", "/in",
                                     "--binaries", "/bin", "--output", str(Path(tmp) / "o"),
                                     "--dry-run", *extra])
            return status, out.getvalue()

    def test_dry_run_and_manual_stop(self):
        points = sweep.plan_phase("C", {"zero_copy_ipc_o2a": {"64": 3.7, "1024": 3.6}})
        status, text = self.run_driver(points)
        self.assertEqual(status, 3)
        self.assertIn("manual step for C-I4-rq-half", text)
        lines = [json.loads(line) for line in text.splitlines() if line.startswith("{")]
        self.assertEqual(len(lines), sum(1 for p in points
                                         if p["block"] < "C-I4"))  # stops at the first gate
        status, text = self.run_driver(points, "--accept-manual", "C-I4-rq-half",
                                       "C-I4-rq-double")
        self.assertEqual(status, 3)
        self.assertIn("--port1-rx-core is required", text)
        status, text = self.run_driver(points[:3])
        self.assertEqual(status, 0)
        self.assertIn("run_point.py", text)


class SummaryTest(unittest.TestCase):
    def test_summary_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            p = sweep.point("A-o2a", "zero_copy_ipc_o2a", 64, 3.7, 1, "ingress")
            directory = sweep.point_dir(base, p)
            Scenario(intervals=4).at(2, 30, free=0).write(directory / "raw")
            (directory / "raw/p2-point.json").write_text(json.dumps(dict(p, status=0)))
            (directory / "point.json").write_text(json.dumps(
                {"offered_mpps": 3.7, "rx_mpps": 3.69, "loss_pct": 0.2,
                 "cycles_per_packet": 900.0, "errors": []}))
            failed = sweep.point_dir(base, dict(p, repetition=2))
            (failed / "raw").mkdir(parents=True)
            (failed / "raw/p2-point.json").write_text(json.dumps(dict(p, repetition=2, status=1)))
            config = base / "amma.env"
            config.write_text("DUT_DPDK=ens1\nDUT_AF_XDP=ens0\n")
            out = io.StringIO()
            with redirect_stdout(out):
                summarize.main([str(base), "--config", str(config)])
            rows = list(csv.DictReader(io.StringIO(out.getvalue())))
            self.assertEqual(len(rows), 2)
            good = next(r for r in rows if r["repetition"] == "1")
            self.assertEqual(good["umem_exhaustion_drops"], "30")
            self.assertEqual(good["loss_pct"], "0.2")
            self.assertTrue((directory / "raw/ingress-rootcause.json").exists())
            bad = next(r for r in rows if r["repetition"] == "2")
            self.assertIn("missing", bad["analysis_error"])


if __name__ == "__main__":
    unittest.main()
