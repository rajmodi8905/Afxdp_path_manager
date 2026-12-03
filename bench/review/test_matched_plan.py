import unittest
import importlib.util
from pathlib import Path

from matched_plan import plan


class MatchedResources(unittest.TestCase):
    def test_new_baseline_requires_explicit_selection_without_changing_old_matrix(self):
        source = Path(__file__).resolve().parents[1] / 'paper/run_point.py'
        spec = importlib.util.spec_from_file_location('matched_run_point_test', source)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(7, len(module.RUNNERS))
        self.assertNotIn('upstream_onvm_af_xdp', module.RUNNERS)
        old = module.point_runners({})
        matched = module.point_runners({'BENCH_MATCHED_BASELINES': '1'})
        self.assertEqual('baselines/open_netvm/run.sh', old['upstream_open_netvm'])
        self.assertEqual('baselines/onvm_af_xdp/run.sh', matched['upstream_open_netvm'])
        self.assertEqual('baselines/onvm_af_xdp/run.sh', old['upstream_onvm_af_xdp'])

    def test_no_cpu_overlap_and_four_nf_cap_for_all_baselines(self):
        for kind in ('native', 'onvm', 'stock-onvm', 'onvm-af-xdp'):
            for length in range(1, 5):
                p = plan(kind, length)
                roles = list(p['roles'].values())
                self.assertEqual(len(roles), len(set(roles)))
                self.assertLessEqual(set(roles), set(range(24, 32)))
                self.assertEqual(p['rx_queues'], p['tx_queues'])
                self.assertEqual(int(p['nf_mask'], 16).bit_count(), length)
            with self.assertRaises(ValueError):
                plan(kind, 5)

    def test_dedicated_placements_match_between_manager_and_baselines(self):
        for length in range(2, 5):
            reference = plan('onvm', length)['roles']
            for kind in ('native', 'stock-onvm', 'onvm-af-xdp'):
                self.assertEqual(plan(kind, length)['roles'], reference)


if __name__ == '__main__':
    unittest.main()
