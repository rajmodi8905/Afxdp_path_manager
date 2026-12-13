"""Experiment-E2 opt-in PMD selection in the matched controller."""

import os
from pathlib import Path
import unittest
from unittest import mock

import chains
from matched_baselines import Matched, expected_executables, point_environment
from matched_plan import all_plans, plan
import pmd_build

STOCK = '/baseline/upstream/onvm/onvm_mgr/build/onvm_mgr'


def without_selection():
    environment = {k: v for k, v in os.environ.items() if k != pmd_build.ENV}
    return mock.patch.dict(os.environ, environment, clear=True)


class MatchedPmdSelectionTests(unittest.TestCase):
    def test_unset_selection_leaves_environment_and_binaries_unchanged(self):
        with without_selection():
            for p in all_plans():
                env = point_environment(p, Path('/inputs'), Path('/impl'), Path('/baseline'))
                self.assertNotIn(pmd_build.ENV, env)
                expected = expected_executables(p, Path('/inputs'), Path('/impl'), Path('/baseline'))
                if p['kind'] in ('stock-onvm', 'onvm-af-xdp'):
                    self.assertEqual(1, expected[STOCK])

    def test_selection_reaches_only_af_xdp_points_and_their_manager(self):
        with without_selection(), mock.patch.dict(os.environ, {pmd_build.ENV: 'fixed', 'BENCH_OTHER': 'x'}):
            for kind in ('native', 'onvm', 'stock-onvm', 'onvm-af-xdp'):
                p = plan(kind, 2)
                env = point_environment(p, Path('/inputs'), Path('/impl'), Path('/baseline'))
                self.assertEqual('fixed' if kind == 'onvm-af-xdp' else None, env.get(pmd_build.ENV))
                self.assertNotIn('BENCH_OTHER', env)
            expected = expected_executables(plan('onvm-af-xdp', 2), Path('/inputs'), Path('/impl'), Path('/baseline'))
            self.assertEqual(1, expected['/baseline/pmd/fixed/upstream/onvm/onvm_mgr/build/onvm_mgr'])
            self.assertNotIn(STOCK, expected)
            stock = expected_executables(plan('stock-onvm', 2), Path('/inputs'), Path('/impl'), Path('/baseline'))
            self.assertEqual(1, stock[STOCK])

    def test_invalid_selection_is_refused(self):
        with mock.patch.dict(os.environ, {pmd_build.ENV: 'patched'}):
            with self.assertRaises(pmd_build.BuildError):
                expected_executables(plan('onvm-af-xdp', 1), Path('/inputs'), Path('/impl'), Path('/baseline'))

    def test_resume_requires_the_recorded_selection(self):
        campaign = Matched.__new__(Matched)
        campaign.args = mock.Mock(baseline=Path('/baseline'))
        with mock.patch.object(chains.Chains, 'verify'):
            for recorded, selected, accepted in ((None, None, True), (None, 'fixed', False),
                                                 ('fixed', None, False), ('fixed', 'fixed', True),
                                                 ('fixed', 'fixed-counters', False)):
                protocol = {'baseline_root': str(Path('/baseline').resolve())}
                if recorded:
                    protocol['onvm_af_xdp_pmd'] = recorded
                campaign.manifest = {'protocol': protocol}
                with self.subTest(recorded=recorded, selected=selected), without_selection(), \
                        mock.patch.dict(os.environ, {pmd_build.ENV: selected} if selected else {}):
                    if accepted:
                        campaign.verify()
                    else:
                        with self.assertRaisesRegex(RuntimeError, 'PMD build selection changed'):
                            campaign.verify()


if __name__ == '__main__':
    unittest.main()
