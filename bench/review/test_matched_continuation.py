from argparse import Namespace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from continue_matched_baselines import Driver, third_stage_ready


class MatchedHandoffTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.base = Path(self.directory.name)
        self.lock = self.base / 'hardware.lock'
        self.lock.touch()
        self.args = Namespace(base=self.base, hardware_lock=self.lock, sdk=Path('/sdk'), baseline=Path('/baseline'),
                              analysis_python=Path('/analysis/python'), build_user='builder', git_sha='prepared')
        self.write('experiment-plan.json', {'stages': [{'id': '03', 'status': 'pending'}, {'id': '04', 'status': 'pending'}]})

    def write(self, name, value):
        path = self.base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value))

    def previous_complete(self, profile=True):
        self.write('experiment-plan.json', {'stages': [{'id': '03', 'status': 'measured', 'completed_cases': 24},
                                                     {'id': '04', 'status': 'pending'}]})
        self.write('03-copy-attribution/analysis/report-status.json',
                   {'acquisition_status': 'complete', 'completed_cases': 24, 'profile_attribution_validated': profile})

    def test_stage_three_must_have_the_full_validated_case_count(self):
        for status in ('pending', 'active', 'stopped', 'qualifying'):
            self.assertFalse(third_stage_ready({'stages': [{'id': '03', 'status': status, 'completed_cases': 24}]}))
        self.assertFalse(third_stage_ready({'stages': [{'id': '03', 'status': 'measured', 'completed_cases': 23}]}))
        with self.assertRaises(ValueError):
            third_stage_ready({'stages': []})

    def test_waiting_driver_cannot_start_a_build_or_hardware_point(self):
        driver = Driver(self.args)
        with patch('continue_matched_baselines.time.sleep', side_effect=InterruptedError), patch.object(driver, 'command') as command:
            with self.assertRaises(InterruptedError):
                driver.run()
            command.assert_not_called()

    def test_profile_validation_is_required_before_building(self):
        self.previous_complete(profile=False)
        driver = Driver(self.args)
        with patch.object(driver, 'command') as command:
            with self.assertRaisesRegex(RuntimeError, 'profiling report is incomplete'):
                driver.run()
            command.assert_not_called()

    def run_driver(self, qualified=True):
        self.previous_complete()
        driver = Driver(self.args)
        commands = []
        def command(name, arguments, **kwargs):
            commands.append(name)
            if name == '04-qualification':
                self.write('04-matched-stock-kernel/campaign-status.json', {'status': 'qualified' if qualified else 'stopped'})
            if name == '04-independent-endpoint-audit':
                self.write('04-matched-stock-kernel/analysis/qualification-status.json',
                           {'qualified_points': 16, 'review_item_4_complete': False})
            if name == '04-independent-subset-report':
                self.write('04-matched-stock-kernel/analysis/report-status.json', {
                    'acquisition_status': 'complete', 'completed_cases': 32, 'review_item_4_complete': False,
                    'excluded_components': {'real-FLASH': 'kernel required', 'AF_XDP-US': 'qualification required'}})
        with patch.object(driver, 'command', side_effect=command), \
                patch('continue_matched_baselines.subprocess.check_output', side_effect=['prepared\n', '']):
            if qualified:
                driver.run()
            else:
                with self.assertRaisesRegex(RuntimeError, 'hardware qualification did not pass'):
                    driver.run()
        return driver, commands

    def test_bad_hardware_qualification_blocks_main_acquisition(self):
        _, commands = self.run_driver(qualified=False)
        self.assertNotIn('04-subset-acquisition', commands)

    def test_only_complete_reported_subset_is_marked_and_missing_baselines_stay_open(self):
        driver, commands = self.run_driver()
        self.assertEqual(commands, ['04-baseline-offline-build', '04-manager-offline-build', '04-manager-offline-test',
                                    '04-review-tests', '04-harness-tests', '04-qualification',
                                    '04-independent-endpoint-audit', '04-subset-acquisition', '04-independent-subset-report'])
        stage = next(stage for stage in json.loads((self.base / 'experiment-plan.json').read_text())['stages'] if stage['id'] == '04')
        self.assertEqual('partially-measured', stage['status'])
        self.assertEqual(32, stage['completed_subset_cases'])
        self.assertFalse(stage['review_item_complete'])
        self.assertEqual({'real-FLASH', 'AF_XDP-US'}, set(stage['pending_components']))
        self.assertFalse(driver.state['overall_task_complete'])
        self.assertFalse(driver.state['review_item_4_complete'])


if __name__ == '__main__':
    unittest.main()
