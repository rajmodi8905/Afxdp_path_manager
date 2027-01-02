#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
import unittest

from emit_matched_crash_tex import macros, score


def trials(**changes):
    rows = []
    for system, signal, gap, left in (('xpm', 'SIGTERM', 95, None), ('xpm', 'SIGKILL', 105, None), ('adapter-stock', 'SIGTERM', 2500, 100),
                                      ('adapter-stock', 'SIGKILL', None, 16000), ('adapter-supervised', 'SIGKILL', 2600, 90)):
        for repeat in range(1, 6):
            row = {'system': system, 'signal': signal, 'repeat': repeat, 'resumed': gap is not None, 'gap_ms': gap}
            row |= {'recovery_verified': True} if system == 'xpm' else {'buffers_in_use_before': 1000, 'buffers_in_use_after': 1000 + left}
            rows.append(row | changes.get(f'{system}-{signal}'.replace('-', '_'), {}))
    return rows


class MatchedCrash(unittest.TestCase):
    def test_all_hold(self):
        self.assertEqual(set(score(trials()).values()), {True})
        values = macros(trials())
        self.assertEqual((values['mc-xpm-gap'], values['mc-xpm-of'], values['mc-stock-kill-resumed']), ('100', '10', '0'))
        self.assertEqual((values['mc-supervised-gap-s'], values['mc-stock-kill-held'], values['mc-M4']), ('2.6', '16{,}000', 'Held'))

    def test_a_lost_adapter_fails_only_its_own_predictions(self):
        found = score(trials(adapter_supervised_SIGKILL={'resumed': False, 'gap_ms': None}))
        self.assertEqual([name for name, holds in found.items() if holds is False], ['M4'])

    def test_an_unbalanced_audit_fails_xpm(self):
        self.assertIs(score(trials(xpm_SIGKILL={'recovery_verified': False}))['M1'], False)

    def test_a_missing_trial_leaves_the_case_open(self):
        found = score([row for row in trials() if (row['system'], row['repeat']) != ('adapter-stock', 5)])
        self.assertEqual([name for name, holds in found.items() if holds is None], ['M2', 'M3', 'M5'])


if __name__ == '__main__':
    unittest.main()
