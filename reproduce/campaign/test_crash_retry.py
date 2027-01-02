#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Checks for resuming a campaign after the host stopped during a trial."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / 'bench/review')]
from crash_retry import record_interrupted

TRIAL = 'points/xpm/64/00002-survey-1000-r1'


class InterruptedTrial(unittest.TestCase):
    def campaign(self, base, written, points=()):
        failed = base / TRIAL
        (failed / 'raw').mkdir(parents=True)
        (failed / 'raw/manager.log').write_text('partial')
        failed.with_suffix('.log').write_text('started')
        for path in (failed / 'raw/manager.log', failed / 'raw', failed, failed.with_suffix('.log')):
            os.utime(path, (written, written))
        return {'current': {'directory': TRIAL}, 'points': list(points)}

    def test_records_a_trial_older_than_the_boot(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            state = self.campaign(base, 1000)
            self.assertTrue(record_interrupted(base, state, booted=2000))
            self.assertIsNone(state['current'])
            self.assertEqual([row['classification'] for row in state['points']], ['invalid'])
            self.assertEqual(json.loads((base / 'campaign-status.json').read_text()), state)
            evidence = json.loads((base / TRIAL / 'host-interruption.json').read_text())
            self.assertEqual(evidence['files_left'], ['raw/manager.log'])

    def test_ignores_a_trial_from_the_current_boot(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            state = self.campaign(base, 3000)
            self.assertFalse(record_interrupted(base, state, booted=2000))
            self.assertEqual(state['points'], [])

    def test_keeps_a_trial_that_was_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            done = {'relative': TRIAL, 'classification': 'valid'}
            state = self.campaign(base, 1000, [done])
            self.assertFalse(record_interrupted(base, state, booted=2000))
            self.assertEqual(state['points'], [done])


if __name__ == '__main__':
    unittest.main()
