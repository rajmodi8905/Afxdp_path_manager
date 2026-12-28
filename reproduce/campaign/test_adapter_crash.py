#!/usr/bin/env python3
"""The crash report on receive series with a known outcome."""
from pathlib import Path
import sys
import tempfile
import types
import unittest

# The report needs none of the hardware modules.
for name in ('interleaved', 'paths', 'run_same_program', 'adapter_plan', 'build_record'):
    module = types.ModuleType(name)
    module.ndr = module.hardware_lock = module.plan = None
    module.HARNESS, module.Repeating = Path('/nonexistent'), object
    sys.modules[name] = module
import run_adapter_crash as crash

KILL = 9_000_000_000


def write(path, resumes_at_ms):
    (path / 'raw').mkdir(parents=True)
    lines, received = ['realtime_ns,monotonic_ns,warmup_offered,warmup_received,measured_offered,measured_received'], 0
    for tick in range(0, 3101):
        now, sending = tick * 10_000_000, min(tick, 3000)
        down = now > KILL and (resumes_at_ms is None or now < KILL + resumes_at_ms * 1_000_000)
        received += 0 if down or tick == 0 or tick > 3000 else 10_000
        lines.append(f'{now},{now},0,0,{sending * 10_000},{received}')
    (path / 'raw/rx-series.csv').write_text('\n'.join(lines) + '\n')


class Report(unittest.TestCase):
    def report(self, resumes_at_ms):
        with tempfile.TemporaryDirectory() as directory:
            write(Path(directory), resumes_at_ms)
            return crash.receive_series(Path(directory), KILL)

    def test_permanent_outage(self):
        result = self.report(None)
        self.assertAlmostEqual(result['delivered_share_before'], 1, places=3)
        self.assertEqual(result['delivered_share_last_10s'], 0)
        self.assertEqual(result['last_delivery_after_kill_ms'], 0)

    def test_new_instance_keeps_the_eal_option(self):
        command = [b'nf', b'-l', b'26', b'-n', b'4', b'--no-pci', b'--', b'-r', b'3', b'-n', b'3', b'-m', b'--', b'--native', b'x']
        self.assertEqual(crash.without_instance(command),
                         [b'nf', b'-l', b'26', b'-n', b'4', b'--no-pci', b'--', b'-r', b'3', b'-m', b'--', b'--native', b'x'])

    def test_spare_core_changes_only_the_eal_core(self):
        command = [b'nf', b'-l', b'26', b'-n', b'4', b'--', b'-r', b'3', b'-m', b'--', b'-l', b'9']
        self.assertEqual(crash.on_core(command, 29),
                         [b'nf', b'-l', b'29', b'-n', b'4', b'--', b'-r', b'3', b'-m', b'--', b'-l', b'9'])

    def test_recovery(self):
        result = self.report(300)
        self.assertAlmostEqual(result['delivered_share_last_10s'], 1, places=3)
        self.assertGreater(result['last_delivery_after_kill_ms'], 20_000)


if __name__ == '__main__':
    unittest.main()
