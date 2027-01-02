#!/usr/bin/env python3
"""The recovery scorer against a simulated queue whose backlog is known."""
from pathlib import Path
import tempfile
import unittest

import score_copy_states as score


def simulate(path, lead_pps, tested_pps, capacity, pool=32768, seconds=10, fast=None, collapses_at=None):
    """Fluid queue sampled every 10 ms. After collapses_at the service rate is capacity."""
    (path / 'raw').mkdir(parents=True)
    step, queue = .001, 0.0
    offered = received = 0.0
    lines = ['realtime_ns,monotonic_ns,warmup_offered,warmup_received,measured_offered,measured_received', '0,5000000000,9,9,0,0']
    if fast is None:   # the warmup ran at the lead-in rate, so the pool is full
        queue = pool
    for tick in range(1, int(seconds / step) + 201):
        now = tick * step
        rate = 0 if now > seconds else lead_pps if now <= score.LEAD_S else tested_pps
        service = capacity if fast is None or now > collapses_at else fast
        arriving = rate * step
        offered += arriving
        leaving = min(queue + arriving, service * step)
        queue = min(pool, queue + arriving - leaving)
        received += leaving
        if tick % 10 == 4:
            lines.append(f'0,{5000000000 + tick * 1000000},9,9,{int(offered)},{int(received)}')
    (path / 'raw/rx-series.csv').write_text('\n'.join(lines) + '\n')
    return score.series(path)


class Recovery(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name)

    def tearDown(self):
        self.directory.cleanup()

    def test_served_backlog_and_drain_time(self):
        for number, share in enumerate((.80, .90, .95)):
            slow = 2_100_000
            result = score.recovery(simulate(self.path / str(number), 4_300_000, share * slow, slow), share * slow)
            self.assertAlmostEqual(result['served_backlog'] / score.POOL_FRAMES, 1, delta=.03)
            self.assertAlmostEqual(result['drain_ms'] / (1000 * score.POOL_FRAMES / ((1 - share) * slow)), 1, delta=.08)

    def test_no_recovery_above_the_slow_rate(self):
        slow = 2_100_000
        result = score.recovery(simulate(self.path / 'a', 4_300_000, 1.1 * slow, slow), 1.1 * slow)
        self.assertAlmostEqual(result['tail_mpps'], 2.1, delta=.02)
        self.assertIsNone(result['drain_ms'])
        self.assertGreater(result['loss_after_100ms_pct'], 5)

    def test_collapse_time_after_a_gentle_start(self):
        slow = 2_100_000
        points = simulate(self.path / 'b', .5 * slow, 1.1 * slow, slow, fast=3_900_000, collapses_at=5.0)
        self.assertAlmostEqual(score.collapse_ms(points, 1.1 * slow, slow), 3000, delta=60)
        points = simulate(self.path / 'c', .5 * slow, 1.1 * slow, slow, fast=3_900_000, collapses_at=99)
        self.assertIsNone(score.collapse_ms(points, 1.1 * slow, slow))


if __name__ == '__main__':
    unittest.main()
