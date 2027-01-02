# SPDX-License-Identifier: BSD-3-Clause
import unittest

from export_december28 import split
from score_nf_cost import capacity, score


def rows(experiment, system, rate, size=1518, added='', phase='saturated', confirmed='', depth=''):
    return [{'experiment': experiment, 'system': system, 'frame_bytes': str(size), 'added_ns': str(added), 'scan_bytes': str(depth), 'phase': phase,
             'delivered_mpps': str(rate), 'confirmed_group': confirmed, 'state': 'valid'}] * 3


class Score(unittest.TestCase):
    def sweep(self, copy_at_600):
        trials = []
        for work, transfer, copy in ((0, 4.0, 2.0), (300, 3.0, 2.0), (600, 1.58, copy_at_600)):
            trials += rows('nf-cost', 'transfer', transfer, added=work) + rows('nf-cost', 'copy', copy, added=work)
        return score(trials)

    def test_model_holds_and_locates_the_crossover(self):
        result = self.sweep(1.57)
        self.assertTrue(result['N1'][0])
        self.assertTrue(result['N2'][0])
        self.assertEqual(result['N2'][1]['crossover_ns'], 467)

    def test_a_remaining_lead_refutes(self):
        result = self.sweep(1.3)
        self.assertFalse(result['N1'][0])
        self.assertFalse(result['N2'][0])

    def test_chain_and_program(self):
        trials = rows('real-chain-nf_router', 'xpm-redirect', 3.0, confirmed='1') + rows('real-chain-nf_router', 'xpm-copy', 2.8, confirmed='1')
        for size in (64, 1024):
            trials += rows('program-cost', 'xpm-redirect', 4.1, size) + rows('program-cost', 'xpm-classifier', 3.8, size)
        result = score(trials)
        self.assertFalse(result['N3'][0])
        self.assertTrue(result['K1'][0] and result['K2'][0])

    def test_scan_depth(self):
        trials = []
        for depth, transfer, copy in ((64, 3.0, 2.0), (512, 2.6, 2.02), (1472, 1.8, 1.79)):
            trials += rows('scan-depth', 'xpm-redirect', transfer, depth=depth) + rows('scan-depth', 'xpm-copy', copy, depth=depth)
        result = score(trials)
        self.assertTrue(result['R1'][0] and result['R2'][0] and result['R3'][0])
        self.assertEqual(result['R1'][1][64], 50.0)
        slower = [row | {'delivered_mpps': '1.5'} if (row['system'], row['scan_bytes']) == ('xpm-copy', '1472') else row for row in trials]
        self.assertFalse(score(slower)['R2'][0])

    def test_labels(self):
        self.assertEqual(split('scan-depth', 'xpm-copy-d256'), ('xpm-copy', 'saturated'))
        self.assertEqual(split('scan-depth', 'adapter-fused-qualification-d1472'), ('adapter-fused', 'qualification'))
        self.assertEqual(split('nf-cost', 'adapter-fused-w300'), ('adapter-fused', 'saturated'))
        self.assertEqual(split('nf-cost', 'copy-qualification-w1200'), ('copy', 'qualification'))
        self.assertEqual(split('nf-cost', 'transfer-confirm1'), ('transfer', 'confirm1'))
        self.assertEqual(split('real-chain-nf_router', 'xpm-copy-common-load'), ('xpm-copy', 'common-load'))
        self.assertEqual(split('copy-states', 'sizes-on'), ('xpm-redirect-copy-on', 'sizes'))
        self.assertEqual(split('copy-states', 'qualification'), ('xpm-redirect-copy-qualification', 'qualification'))
        self.assertEqual(split('program-cost', 'xpm-classifier-saturated'), ('xpm-classifier', 'saturated'))


class Capacity(unittest.TestCase):
    def cells(self, adapter_at_400=2.6, with_copy=True):
        trials = []
        for work, transfer, overloaded in ((200, 4.0, 4.2), (400, 2.3, 2.3), (600, 1.6, 1.6)):
            trials += rows('nf-cost', 'transfer', overloaded, added=work)
            trials += rows('capacity-by-cost', 'transfer', transfer, added=work, phase='confirmation', confirmed='1')
            for system in ('adapter-dedicated', 'adapter-fused'):
                trials += rows('nf-cost', system, 1.0, added=work)
                rate = adapter_at_400 if work == 400 else 1.5
                trials += rows('capacity-by-cost', system, rate, added=work, phase='confirmation', confirmed='1')
        for size, transfer, copy in ((64, 4.0, 3.9), (512, 4.0, 3.5), (1024, 4.0, 2.7)):
            trials += rows('capacity-by-size', 'transfer', transfer, size, phase='confirmation', confirmed='1')
            if with_copy:
                trials += rows('capacity-by-size', 'copy', copy, size, phase='confirmation', confirmed='1')
        return capacity(trials)

    def test_verdicts(self):
        found = self.cells(adapter_at_400=2.2)
        self.assertEqual({name: holds for name, (holds, _) in found.items()}, {'L1': True, 'L2': True, 'L3': True, 'Z1': True})
        self.assertFalse(self.cells()['L3'][0])

    def test_missing_rate_leaves_the_comparison_open(self):
        self.assertNotIn('Z1', self.cells(with_copy=False))


if __name__ == '__main__':
    unittest.main()
