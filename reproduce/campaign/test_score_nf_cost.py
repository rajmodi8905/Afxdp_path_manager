# SPDX-License-Identifier: BSD-3-Clause
import unittest

from export_december28 import split
from score_nf_cost import score


def rows(experiment, system, rate, size=1518, added='', phase='saturated', confirmed=''):
    return [{'experiment': experiment, 'system': system, 'frame_bytes': str(size), 'added_ns': str(added), 'phase': phase,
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

    def test_labels(self):
        self.assertEqual(split('nf-cost', 'adapter-fused-w300'), ('adapter-fused', 'saturated'))
        self.assertEqual(split('nf-cost', 'copy-qualification-w1200'), ('copy', 'qualification'))
        self.assertEqual(split('nf-cost', 'transfer-confirm1'), ('transfer', 'confirm1'))
        self.assertEqual(split('real-chain-nf_router', 'xpm-copy-common-load'), ('xpm-copy', 'common-load'))
        self.assertEqual(split('copy-states', 'sizes-on'), ('xpm-redirect-copy-on', 'sizes'))
        self.assertEqual(split('copy-states', 'qualification'), ('xpm-redirect-copy-qualification', 'qualification'))
        self.assertEqual(split('program-cost', 'xpm-classifier-saturated'), ('xpm-classifier', 'saturated'))


if __name__ == '__main__':
    unittest.main()
