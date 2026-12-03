import importlib.util
from pathlib import Path
import unittest

S = importlib.util.spec_from_file_location('report', Path(__file__).with_name('report_ndrpdr.py'))
M = importlib.util.module_from_spec(S)
S.loader.exec_module(M)


class Summaries(unittest.TestCase):
    def test_constant_runs_have_zero_width_interval(self):
        self.assertEqual(M.interval([12.0] * 5, samples=100), (12.0, 12.0, 12.0))

    def test_bootstrap_is_reproducible_and_bounds_median(self):
        values = [1., 2., 3., 4., 9.]
        first = M.interval(values, samples=500)
        self.assertEqual(first, M.interval(values, samples=500))
        self.assertLessEqual(first[1], first[0])
        self.assertGreaterEqual(first[2], first[0])
        self.assertEqual(first[0], 3)

    def test_does_not_silently_accept_incomplete_groups(self):
        with self.assertRaises(ValueError):
            M.interval([1., 2., 3.])
        with self.assertRaises(ValueError):
            M.interval([1., 2., float('nan'), 4., 5.])


if __name__ == '__main__':
    unittest.main()
