#!/usr/bin/env python3
"""Checks for the cross-session E2 statistics."""
import csv
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIELDS = ["session", "frame_bytes", "phase", "repeat", "contrast", "metric", "xpm_redirect",
          "reference", "difference", "difference_pct"]


def write(path, sessions):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        for name, (xpm, ref) in sessions.items():
            for repeat, (a, b) in enumerate(zip(xpm, ref), 1):
                writer.writerow(dict(session=name, frame_bytes=64, phase="confirmation", repeat=repeat,
                                     contrast="xpm-redirect vs adapter-fused", metric="rx_mpps",
                                     xpm_redirect=a, reference=b, difference=a - b, difference_pct=0))
                writer.writerow(dict(session=name, frame_bytes=64, phase="common", repeat=repeat,
                                     contrast="xpm-redirect vs adapter-fused", metric="rx_mpps",
                                     xpm_redirect=99, reference=1, difference=0, difference_pct=0))


def run(sessions, margin=5.0):
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        write(tmp / "paired.csv", sessions)
        subprocess.run([sys.executable, "-I", str(HERE / "cross_session_e2.py"), "--paired", str(tmp / "paired.csv"),
                        "--output", str(tmp / "out"), "--margin-pct", str(margin), "--draws", "2000"], check=True)
        with (tmp / "out/cross-session.csv").open(newline="") as stream:
            return list(csv.DictReader(stream))


class CrossSession(unittest.TestCase):
    def test_equal_systems_with_small_spread_are_equivalent(self):
        base = [3.60, 3.61, 3.59, 3.60, 3.62]
        sessions = {f"s{i}": ([v + d for v in base], [v + d + e for v in base])
                    for i, (d, e) in enumerate([(0, .01), (-.2, -.01), (.1, 0)], 1)}
        (row,) = run(sessions)
        self.assertEqual(row["sessions"], "3")
        self.assertEqual(row["tost_equivalent"], "True")
        self.assertEqual(row["verdict"], "equivalent")
        self.assertLess(float(row["ratio_ci95_low"]), 1.0)
        self.assertGreater(float(row["ratio_ci95_high"]), 1.0)

    def test_ten_percent_gap_is_not_equivalent(self):
        base = [3.60, 3.61, 3.59, 3.60, 3.62]
        sessions = {f"s{i}": ([v * 1.10 + d for v in base], [v + d for v in base])
                    for i, d in enumerate([0, .05, -.05], 1)}
        (row,) = run(sessions)
        self.assertEqual(row["tost_equivalent"], "False")
        self.assertEqual(row["verdict"], "higher")
        self.assertGreater(float(row["ratio_ci95_low"]), 1.05)

    def test_single_session_reports_no_interval(self):
        base = [3.60, 3.61, 3.59, 3.60, 3.62]
        (row,) = run({"s1": (base, base)})
        self.assertEqual(row["ratio_ci95_low"], "NA")
        self.assertEqual(row["tost_equivalent"], "NA")
        self.assertEqual(row["verdict"], "single session")

    def test_common_phase_is_ignored(self):
        base = [3.60, 3.61, 3.59, 3.60, 3.62]
        (row,) = run({"s1": (base, base), "s2": (base, base)})
        self.assertAlmostEqual(float(row["median_session_ratio"]), 1.0)


if __name__ == "__main__":
    unittest.main()
