#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
import unittest

from emit_december28_tex import classifier_layout, joined, macros, tuned


def row(system, rate, loss, confirmed='', phase='confirmation', experiment='same-program-onvm-1nf', added=''):
    return {'experiment': experiment, 'system': system, 'phase': phase, 'frame_bytes': '1024', 'added_ns': added, 'scan_bytes': '', 'state': 'valid',
            'delivered_mpps': str(rate), 'loss_pct': str(loss), 'confirmed_group': confirmed, 'p50_us': '', 'p99_us': '',
            'cycles_per_packet': '', 'cache_misses_per_packet': ''}


class Macros(unittest.TestCase):
    def test_rates_leads_and_missing_confirmation(self):
        rows = [row('xpm-redirect', 4.4, 0, '1')] * 5 + [row('onvm-af-xdp', 4.0, 0, '1')] * 5
        rows += [row('xpm-redirect', 4.9, 9, phase='survey'), row('onvm-af-xdp', 5.0, 9, phase='survey')]
        rows += [row('xpm-classifier', 4.4, .5, '0'), row('xpm-redirect', 9, 50, phase='qualification')]
        values = macros(rows)
        self.assertEqual(values['d28-onvm1-xpm-redirect-1024-pdr'], '4.400')
        self.assertEqual(values['d28-onvm1-xpm-redirect-1024-over-onvm-af-xdp-pdr'], '+10.0')
        self.assertEqual(values['d28-onvm1-xpm-redirect-1024-over-onvm-af-xdp-sat'], '$-$2.0')
        self.assertEqual(values['d28-onvm1-xpm-redirect-1024-sat-n'], '1')
        self.assertEqual(values['d28-onvm1-xpm-classifier-1024-pdr'], r'\textemdash{}')
        self.assertNotIn('d28-onvm1-xpm-classifier-1024-over-onvm-af-xdp-pdr', values)

    def test_incomplete_confirmation_is_an_error(self):
        with self.assertRaises(ValueError):
            macros([row('flash', 4, 0, '1')] * 4)

    def test_the_second_part_of_session_2_replaces_the_interrupted_size(self):
        def part(experiment, size, ours, theirs):
            return [dict(row(system, rate, 0, '1', experiment=experiment), frame_bytes=size, group='1', target_pps='4000000')
                    for system, rate in (('xpm-best', ours), ('dedicated-local', theirs), ('fused-local', theirs)) for _ in range(5)]
        rows = part('xpm-layout-sizes', '512', 4.0, 4.2) + part('layout-session-2', '512', 9.0, 1.0) + part('layout-session-2', '1024', 4.4, 4.0)
        rows += part('layout-session-2-rest', '512', 4.4, 4.0)
        values = tuned(joined(rows))
        self.assertEqual(values['d28-tuned-xpm-512-pdr'], '4.00')
        self.assertEqual(values['d28-tuned-xpm-512-pdr2'], '4.40')
        self.assertEqual(values['d28-tuned-xpm-1024-pdr2'], '4.40')
        self.assertEqual(values['d28-tuned-order-512-pdr'], 'equal')
        self.assertEqual(values['d28-tuned-order-1024-pdr'], 'ahead')
        self.assertEqual(len(joined(rows)), 45)

    def test_the_classifier_outcomes_need_both_sizes(self):
        def cell(size, rates):
            return [dict(row(system, rate, 9, phase='saturated', experiment='classifier-layout'), frame_bytes=size)
                    for system, rate in zip(('xpm-classifier', 'xpm-redirect', 'dedicated-local', 'fused-local'), rates) for _ in range(3)]
        rows = cell('1518', (4.7, 4.8, 4.5, 4.4))
        self.assertEqual(classifier_layout(rows)['d28-clay-L2'], 'Open')
        values = classifier_layout(rows + cell('64', (4.4, 4.8, 4.5, 4.4)))
        self.assertEqual((values['d28-clay-L1'], values['d28-clay-L2'], values['d28-clay-L3']), ('Failed', 'Failed', 'Open'))
        self.assertEqual(values['d28-clay-over-adapters-1518-load'], '+4.4')


if __name__ == '__main__':
    unittest.main()
