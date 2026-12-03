import importlib.util
from pathlib import Path
import unittest

SPEC = importlib.util.spec_from_file_location('ndrpdr', Path(__file__).with_name('ndrpdr.py'))
M = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(M)


def point(rate, capacity, loss=0):
    received = min(rate, capacity) - loss
    return dict(correctness_pass=True, generator_rate_pass=True, cleanup_verified=True,
                offered_packets=rate, received_packets=received)


class ThresholdSearch(unittest.TestCase):
    def test_separates_ndr_and_pdr(self):
        callback = lambda rate: point(rate, 1_000_000)
        ndr = M.search(callback, 1_000_000, 20_000_000, 0)
        pdr = M.search(callback, 1_000_000, 20_000_000, 0.1)
        self.assertLessEqual(ndr['passing_pps'], 1_000_000)
        self.assertGreater(ndr['upper_pps'], 1_000_000)
        self.assertLessEqual(ndr['upper_pps'] - ndr['passing_pps'], 10_000)
        self.assertLessEqual(pdr['passing_pps'], 1_000_000 / 0.999)

    def test_never_invents_a_passing_lower_bound(self):
        result = M.search(lambda rate: point(rate, rate, loss=1), 2_000_000, 10_000_000, 0)
        self.assertIsNone(result['passing_pps'])
        self.assertIn('no passing', result['reason'])

    def test_expands_beyond_historical_seed(self):
        result = M.search(lambda rate: point(rate, 8_000_000), 1_000_000, 20_000_000, 0)
        self.assertGreater(result['passing_pps'], 7_900_000)
        self.assertGreater(result['upper_pps'], 8_000_000)

    def test_reaches_the_wire_cap_without_none_arithmetic(self):
        result = M.search(lambda rate: point(rate, rate), 20_000_000, 1_000_000, 0)
        self.assertEqual(result['passing_pps'], 1_000_000)
        self.assertTrue(result['wire_rate_reached'])

    def test_source_ceiling_is_not_a_dut_loss_boundary(self):
        def callback(rate):
            if rate > 3_000_000:
                raise M.SourceCensored('generator under-rate')
            return point(rate, rate)
        result = M.search(callback, 2_000_000, 20_000_000, 0)
        self.assertTrue(result['source_limited'])
        self.assertLessEqual(result['passing_pps'], 3_000_000)
        self.assertGreater(result['upper_pps'], 3_000_000)

    def test_loss_threshold_cannot_bypass_integrity_or_cleanup(self):
        clean = point(1_000_000, 1_000_000)
        for field in ('correctness_pass', 'generator_rate_pass', 'cleanup_verified'):
            changed = dict(clean, **{field: False})
            self.assertFalse(M.loss_pass(changed, 100))
        self.assertFalse(M.loss_pass(dict(clean, received_packets=1_000_001), 100))


if __name__ == '__main__':
    unittest.main()
