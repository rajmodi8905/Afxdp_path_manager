#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
from pathlib import Path
import unittest

try:
    from run_classifier_layout import CLASSIFIER, contest
except ModuleNotFoundError as error:
    raise unittest.SkipTest(f'harness module missing: {error}')


class Contest(unittest.TestCase):
    def test_the_two_xpm_systems_differ_only_in_the_program(self):
        systems = contest(Path('/i'), Path('/b'), 'port1-tx')
        redirect, classifier = systems['xpm-redirect'], systems['xpm-classifier']
        self.assertEqual(redirect[0], classifier[0])
        self.assertEqual({key for key in redirect[1] if redirect[1][key] != classifier[1].get(key)}, {'BENCH_XDP_PROG'})
        self.assertEqual(classifier[1]['BENCH_XDP_PROG'], CLASSIFIER)
        self.assertEqual(redirect[1].keys(), classifier[1].keys())

    def test_every_system_interrupts_cpu_29(self):
        for name, (_, environment) in contest(Path('/i'), Path('/b'), 'port1-tx').items():
            self.assertEqual((environment['BENCH_DUT_DPDK_IRQ_CPU'], environment['BENCH_DUT_AF_XDP_IRQ_CPU']), ('29', '29'), name)


if __name__ == '__main__':
    unittest.main()
