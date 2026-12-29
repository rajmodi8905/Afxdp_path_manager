#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
import re
import unittest

try:
    from run_best_layouts import CELLS, LAYOUTS, SEEDS, core_plan, systems
except ModuleNotFoundError as error:
    raise unittest.SkipTest(f'harness module missing: {error}')


class BestLayouts(unittest.TestCase):
    def setUp(self):
        old = {'BENCH_DUT_DPDK_IRQ_CPU': '23', 'BENCH_DUT_AF_XDP_IRQ_CPU': '23', 'BENCH_CROSSING_COPY': '0'}
        forwarding = {'xpm-remote': ('xpm', old), 'dedicated-local': ('ded', old), 'fused-local': ('fused', old)}
        real = {'xpm-redirect': ('xpm-real', old), 'xpm-copy': ('xpm-real', old | {'BENCH_CROSSING_COPY': '1'}),
                'adapter-dedicated': ('ded-real', old), 'adapter-fused': ('fused-real', old)}
        self.found = systems(forwarding, real, 'port1-tx', dict.fromkeys(('dedicated', 'fused'), 'irq-beside-rx'))

    def test_all_eight_conditions_have_their_layout_and_interrupts_beside_rx(self):
        self.assertEqual(len(self.found), 8)
        self.assertEqual({env['BENCH_DUT_DPDK_IRQ_CPU'] for _, env in self.found.values()}, {'29'})
        self.assertEqual({env['BENCH_DUT_AF_XDP_IRQ_CPU'] for _, env in self.found.values()}, {'29'})
        for (name, real), (variant, env) in self.found.items():
            self.assertEqual(variant.endswith('-real'), real)
            if name in ('transfer', 'copy'):
                self.assertIn('p1-tx=23', core_plan(env)[0])
                self.assertEqual(env['BENCH_CROSSING_COPY'], '1' if name == 'copy' else '0')
            else:
                self.assertEqual(env['BENCH_ADAPTER_LAYOUT'], 'irq-beside-rx')
                self.assertIn(env['BENCH_ADAPTER_LAYOUT'], LAYOUTS)

    def test_the_export_can_split_every_label(self):
        phase = re.compile(r'(.+?)-(survey|confirm\d+|common-load|saturated|overload|qualification(?:-[wd]\d+)?|[wd]\d+)(?:-try\d+)?')
        for name in {name for name, _ in self.found}:
            for label in CELLS:
                self.assertEqual(phase.fullmatch(f'{name}-{label}')[1], name)
        self.assertLessEqual(set(SEEDS), {name for name, _ in self.found})


if __name__ == '__main__':
    unittest.main()
