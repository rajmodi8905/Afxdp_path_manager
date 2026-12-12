"""Reject incomplete or corrupt historical A/B evidence."""

import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("ab_results", ROOT / "analysis/ab_results.py")
AB = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(AB)


class ABResults(unittest.TestCase):
    def test_all_points_reproduce_gains(self):
        rows = AB.summarize(ROOT / "results/ab")
        self.assertEqual(len(rows), 4)
        self.assertAlmostEqual(rows[0]["gain_pct"], 30.5266, places=3)
        self.assertAlmostEqual(rows[-1]["gain_pct"], 53.0765, places=3)

    def test_incomplete_or_corrupt_evidence_is_rejected(self):
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name) / "ab"
            shutil.copytree(ROOT / "results/ab", directory)
            point = directory / "zc-64-r1.json"
            original = point.read_bytes()
            point.write_text("{}")
            with self.assertRaisesRegex(ValueError, "digest differs"):
                AB.summarize(directory)
            point.write_bytes(original)
            manifest = directory / "manifest.json"
            record = json.loads(manifest.read_text())
            del record["points"]["zc-64-r1.json"]
            manifest.write_text(json.dumps(record))
            with self.assertRaisesRegex(ValueError, "all 24"):
                AB.summarize(directory)


if __name__ == "__main__":
    unittest.main()
