#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
import unittest

from emit_december28_tex import macros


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


if __name__ == '__main__':
    unittest.main()
