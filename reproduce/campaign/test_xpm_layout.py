#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
import unittest

try:
    from run_xpm_layout import HOME, choose, core_plan, layout
except ModuleNotFoundError as error:
    raise unittest.SkipTest(f'harness module missing: {error}')


class Layout(unittest.TestCase):
    def test_every_cpu_has_one_role_and_the_interrupts_get_the_free_one(self):
        for moved, home in HOME.items():
            env = layout(moved)
            workers = [int(cpu) for name in ('BENCH_NATIVE_NF_CORES', 'BENCH_ONVM_NF_CORES', 'BENCH_PORT0_RX_CORE', 'BENCH_PORT0_TX_CORE',
                                             'BENCH_PORT1_RX_CORE', 'BENCH_PORT1_TX_CORE') for cpu in env[name].split(',')]
            self.assertEqual(sorted(workers + [home]), list(range(23, 32)))
            self.assertEqual({env['BENCH_MANAGER_CORE'], env['BENCH_DUT_DPDK_IRQ_CPU'], env['BENCH_DUT_AF_XDP_IRQ_CPU']}, {str(home)})

    def test_moving_the_second_native_nf_is_the_earlier_layout(self):
        env = layout('native-2')
        self.assertEqual((env['BENCH_MANAGER_CORE'], env['BENCH_NATIVE_NF_CORES']), ('27', '26,23'))
        self.assertEqual(core_plan(env)[0], 'Core plan: p0-rx=24 p0-tx=25 manager=27 p1-rx=28 p1-tx=29')

    def test_the_rule_weighs_both_sizes_and_needs_both(self):
        rows = [(moved, size, 4.0) for moved in HOME for size in (64, 1518)] + [('onvm-1', 64, 4.6), ('onvm-1', 64, 4.6)]
        self.assertEqual(choose(rows)[0], 'onvm-1')
        self.assertNotIn('port0-rx', choose([row for row in rows if row[:2] != ('port0-rx', 64)])[1])


if __name__ == '__main__':
    unittest.main()
