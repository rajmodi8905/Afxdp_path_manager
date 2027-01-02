#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

try:
    from run_adapter_layout import ADAPTERS, LAYOUTS, candidates, choose, in_layout
    from adapter_plan import plan
except ModuleNotFoundError as error:
    raise unittest.SkipTest(f'harness module missing: {error}')


class AdapterLayout(unittest.TestCase):
    def test_every_layout_keeps_the_threads_and_interrupts_apart_on_the_nic_node(self):
        for mode in ADAPTERS:
            usual = plan(mode)
            for name, (cpu, _) in LAYOUTS.items():
                with patch.dict(os.environ, BENCH_ADAPTER_LAYOUT=name):
                    placement = plan(mode)
                cpus = list(placement['roles'].values())
                self.assertEqual(len(cpus), len(set(cpus)))
                self.assertLessEqual(set(cpus), set(range(24, 32)))
                self.assertEqual(placement['roles']['irq'], cpu)
                self.assertEqual([nf['args'] for nf in placement['nfs']], [nf['args'] for nf in usual['nfs']])

    def test_the_environment_selects_the_layout_and_its_interrupt_cpu(self):
        systems = {f'{mode}-local': (variant, {'kept': '1'}) for mode, variant in ADAPTERS.items()}
        found = candidates(systems)
        self.assertEqual(len(found), len(ADAPTERS) * len(LAYOUTS))
        variant, environment = found['fused-irq-beside-tx']
        self.assertEqual((variant, environment['BENCH_ADAPTER_LAYOUT'], environment['BENCH_DUT_DPDK_IRQ_CPU'], environment['kept']),
                         (ADAPTERS['fused'], 'irq-beside-tx', '24', '1'))

    def test_a_manager_in_another_layout_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            raw = Path(directory) / 'raw'
            raw.mkdir()
            with patch.dict(os.environ, BENCH_ADAPTER_LAYOUT='rx-beside-tx'):
                (raw / 'adapter-build.json').write_text(json.dumps({'placement': plan('dedicated')}))
            lines = 'Core 24: Running TX thread for NFs 1 to 127\nCore 28: Running master thread\nCore 25: Running RX thread for RX queue 0\n'
            (raw / 'manager.log').write_text(lines)
            self.assertTrue(in_layout(Path(directory), 'dedicated', 'rx-beside-tx'))
            self.assertFalse(in_layout(Path(directory), 'dedicated', 'irq-beside-rx'))
            (raw / 'manager.log').write_text(lines.replace('Core 25: Running RX', 'Core 26: Running RX'))
            self.assertFalse(in_layout(Path(directory), 'dedicated', 'rx-beside-tx'))

    def test_the_rule_works_over_adapter_layouts(self):
        rows = [(name, size, 4.0 + .1 * (name == 'irq-beside-tx')) for name in LAYOUTS for size in (64, 1518)]
        self.assertEqual(choose(rows, LAYOUTS)[0], 'irq-beside-tx')


if __name__ == '__main__':
    unittest.main()
