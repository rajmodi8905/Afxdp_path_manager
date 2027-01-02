#!/usr/bin/env python3
"""The matched crash test's commands and report, on series with a known outcome."""
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest

# The report needs none of the hardware modules.
for name in ('interleaved', 'paths', 'run_same_program', 'adapter_plan', 'build_record', 'run_c1', 'run_egress_inline'):
    module = types.ModuleType(name)
    module.ndr = module.hardware_lock = module.plan = module.recovery_audit = module.target_owned = None
    module.REDIRECT, module.VARIANT, module.HARNESS, module.Repeating = {}, 'xpm', Path('/nonexistent'), object
    sys.modules[name] = module
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'bench/review'))
import run_matched_crash as crash

KILL = 9_000_000_000
COMMAND = [b'nf', b'-l', b'30', b'-n', b'4', b'--no-pci', b'--file-prefix=p4', b'--', b'-r', b'1', b'-n', b'1', b'-m', b'--', b'-d', b'2']


class Commands(unittest.TestCase):
    def test_replacement_uses_an_unused_instance(self):
        self.assertEqual(crash.with_instance(COMMAND, 5),
                         [b'nf', b'-l', b'30', b'-n', b'4', b'--no-pci', b'--file-prefix=p4', b'--', b'-n', b'5', b'-r', b'1', b'-m', b'--', b'-d', b'2'])

    def test_supervisor_takes_the_eal_options_and_its_own_core(self):
        self.assertEqual(crash.supervisor_command(COMMAND, b'act', 77)[1:],
                         [b'-l', b'29', b'-n', b'4', b'--no-pci', b'--file-prefix=p4', b'--', b'act', b'1', b'77'])


class Report(unittest.TestCase):
    def report(self, system, back_ms, leaked=0, cleaned=True):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name)
            (path / 'raw').mkdir()
            lines, received = ['realtime_ns,monotonic_ns,warmup_offered,warmup_received,measured_offered,measured_received'], 0
            for tick in range(0, 3101):
                now = tick * 10_000_000
                down = now > KILL and (back_ms is None or now <= KILL + back_ms * 1_000_000)
                received += 0 if down or tick == 0 or tick > 3000 else 10_000
                lines.append(f'{now},{now},0,0,{min(tick, 3000) * 10_000},{received}')
            (path / 'raw/rx-series.csv').write_text('\n'.join(lines) + '\n')
            (path / 'raw/manager.log').write_text('')
            (path / 'raw/replacement.log').write_text('Finished Process Init.\n')
            (path / 'kill.json').write_text(json.dumps({'pid': 7, 'kill_realtime_ns': KILL, 'signal': 'SIGKILL'}))
            log = [{'nf_supervisor': 'ready', 'realtime_ns': 1}, {'nf_supervisor': 'exit', 'realtime_ns': KILL + 1_000_000}]
            if cleaned:
                log.append({'nf_supervisor': 'stop_sent', 'ok': True, 'realtime_ns': KILL + 1_100_000})
            for tick in range(1, 320):
                now = tick * 100_000_000
                log.append({'nf_supervisor': 'pool', 'in_use': 5000 + (leaked if now > KILL else 0),
                            'status': 4 if cleaned and now > KILL + 700_000_000 else 2, 'realtime_ns': now})
            (path / 'raw/supervisor.log').write_text('EAL: text\n' + '\n'.join(json.dumps(row) for row in log) + '\n{"nf_supervisor":"po')
            return crash.outcome(path, system, {'manager_ended_during_trial': False, 'replacement_ended_during_trial': False})

    def test_recovery(self):
        row = self.report('adapter-supervised', 2500)
        self.assertTrue(row['resumed'] and row['stop_sent'])
        self.assertAlmostEqual(row['gap_ms'], 2500, delta=20)
        self.assertEqual((row['buffers_in_use_before'], row['buffers_in_use_after']), (5000, 5000))
        self.assertAlmostEqual(row['manager_cleaned_up_after_ms'], 800, delta=100)

    def test_a_permanent_outage_is_not_a_recovery(self):
        row = self.report('adapter-stock', None, leaked=16000, cleaned=False)
        self.assertFalse(row['resumed'] or row['stop_sent'])
        self.assertIsNone(row['gap_ms'])
        self.assertIsNone(row['manager_cleaned_up_after_ms'])
        self.assertEqual(row['buffers_in_use_after'] - row['buffers_in_use_before'], 16000)

    def test_xpm_has_no_supervisor_log(self):
        row = self.report('xpm', 100)
        self.assertAlmostEqual(row['gap_ms'], 100, delta=20)
        self.assertNotIn('stop_sent', row)


if __name__ == '__main__':
    unittest.main()
