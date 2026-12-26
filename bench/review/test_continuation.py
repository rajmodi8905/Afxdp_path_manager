from argparse import Namespace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from continue_first_stages import Driver


class ContinuationGates(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.base = Path(self.directory.name)
        (self.base / '01-loss-load').mkdir()
        self.lock = self.base / 'hardware.lock'
        self.args = Namespace(base=self.base, hardware_lock=self.lock, chain_git_sha='prepared',
                              analysis_python=Path('/analysis/python'), sdk=Path('/sdk'), build_user='builder')
        self.write('experiment-plan.json', {'stages': [{'id': n, 'status': 'pending'} for n in ('01', '02', '03')]})

    def write(self, relative, value):
        path = self.base / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value))

    def first_complete(self):
        phase = {'rate_pps': 100000, 'survey': {'source_limited': False}}
        self.write('01-loss-load/campaign-status.json', {'status': 'complete', 'cases': {
            f'case-{i}': {'ndr': phase, 'pdr': phase} for i in range(32)}})

    def test_stopped_acquisition_never_triggers_other_work(self):
        self.write('01-loss-load/campaign-status.json', {'status': 'stopped', 'cases': {}, 'error': 'inspect'})
        driver = Driver(self.args)
        with patch('continue_first_stages.time.sleep', side_effect=InterruptedError), \
                patch.object(driver, 'command') as command:
            with self.assertRaises(InterruptedError):
                driver.run()
            command.assert_not_called()
        self.assertEqual(driver.state['acquisition_error'], 'inspect')

    def test_incomplete_matrix_cannot_be_accepted_as_complete(self):
        self.write('01-loss-load/campaign-status.json', {'status': 'complete', 'cases': {'one': {}}})
        driver = Driver(self.args)
        with patch.object(driver, 'command') as command:
            with self.assertRaisesRegex(RuntimeError, 'without 32 cases'):
                driver.run()
            command.assert_not_called()

    def test_bad_qualification_blocks_scaling_acquisition(self):
        self.first_complete()
        driver = Driver(self.args)
        commands = []
        def command(name, arguments, **kwargs):
            commands.append(name)
            if name == '01-validated-report':
                self.write('01-loss-load/analysis/report-status.json',
                           {'acquisition_status': 'complete', 'completed_size_cases': 32})
            if name == '02-qualification':
                self.write('02-chain-length/campaign-status.json', {'status': 'stopped'})
        with patch.object(driver, 'command', side_effect=command), \
                patch('continue_first_stages.subprocess.check_output', side_effect=['prepared\n', '']):
            with self.assertRaisesRegex(RuntimeError, 'qualification did not pass'):
                driver.run()
        self.assertNotIn('02-acquisition', commands)

    def test_complete_first_two_stages_preserve_remaining_work(self):
        self.first_complete()
        driver = Driver(self.args)
        commands = []
        def command(name, arguments, **kwargs):
            commands.append(name)
            if name == '01-validated-report':
                self.write('01-loss-load/analysis/report-status.json',
                           {'acquisition_status': 'complete', 'completed_size_cases': 32})
            if name == '02-qualification':
                self.write('02-chain-length/campaign-status.json', {'status': 'qualified'})
            if name == '02-validated-report':
                self.write('02-chain-length/analysis/report-status.json',
                           {'acquisition_status': 'complete', 'completed_cases': 22})
                self.write('02-chain-length/campaign-status.json', {'status': 'complete', 'cases': {
                    f'case-{i}': {'pdr': {'rate_pps': 100000, 'survey': {'source_limited': False}}}
                    for i in range(22)}})
        with patch.object(driver, 'command', side_effect=command), \
                patch('continue_first_stages.subprocess.check_output', side_effect=['prepared\n', '']):
            driver.run()
        self.assertEqual(commands, ['02-offline-build', '02-offline-tests', '01-validated-report',
                                    '02-qualification', '02-acquisition', '02-validated-report'])
        self.assertFalse(driver.state['overall_task_complete'])
        self.assertEqual(driver.state['next_experiment'], '03')
        stages = json.loads((self.base / 'experiment-plan.json').read_text())['stages']
        self.assertEqual([s['status'] for s in stages], ['measured', 'measured', 'pending'])


if __name__ == '__main__':
    unittest.main()
