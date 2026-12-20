"""The matched driver's --kinds subset (used by follow-up E2)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import matched_baselines  # noqa: E402


class KindsSubset(unittest.TestCase):
    def test_no_subset_keeps_every_plan(self):
        self.assertEqual(matched_baselines.selected_plans(None), matched_baselines.all_plans())

    def test_subset_keeps_only_that_kind_in_order(self):
        plans = matched_baselines.selected_plans(['onvm-af-xdp'])
        self.assertEqual([p['kind'] for p in plans], ['onvm-af-xdp'] * 4)
        self.assertEqual([p['length'] for p in plans], [1, 2, 3, 4])

    def test_two_kinds(self):
        kinds = {p['kind'] for p in matched_baselines.selected_plans(['onvm', 'onvm-af-xdp'])}
        self.assertEqual(kinds, {'onvm', 'onvm-af-xdp'})


if __name__ == '__main__':
    unittest.main()
