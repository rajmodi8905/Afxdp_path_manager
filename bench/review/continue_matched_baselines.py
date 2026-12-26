#!/usr/bin/env python3
"""Release the matched stock-kernel subset only after experiment3 is reported.

This driver preserves the outstanding real-FLASH and AF_XDP-US work. It does
not install packages/kernels, reboot, or claim the review item is complete.
"""

import argparse
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import subprocess
import time

ROOT = Path(__file__).resolve().parents[2]


def third_stage_ready(plan):
    stages = [stage for stage in plan['stages'] if stage['id'] == '03']
    if len(stages) != 1:
        raise ValueError('Experiment3 plan entry missing or duplicated')
    return stages[0]['status'] == 'measured' and stages[0].get('completed_cases') == 24


class Driver:
    def __init__(self, args):
        self.args = args
        self.base = args.base.resolve()
        self.output = self.base / '04-matched-stock-kernel'
        self.plan = self.base / 'experiment-plan.json'
        self.state = {'pid': os.getpid(), 'stage': 'waiting-for-experiment-3',
                      'overall_task_complete': False, 'review_item_4_complete': False,
                      'error': None, 'expected_git_sha': args.git_sha}
        self.save()

    def save(self, **updates):
        self.state.update(updates, updated_utc=datetime.now(timezone.utc).isoformat())
        path = self.base / 'matched-continuation-status.json'
        temporary = path.with_suffix('.pending')
        temporary.write_text(json.dumps(self.state, indent=2) + '\n')
        temporary.replace(path)

    def mark(self, status, **updates):
        plan = json.loads(self.plan.read_text())
        stages = [stage for stage in plan['stages'] if stage['id'] == '04']
        if len(stages) != 1:
            raise ValueError('Experiment4 plan entry missing or duplicated')
        stages[0].update(status=status, **updates)
        temporary = self.plan.with_suffix('.pending')
        temporary.write_text(json.dumps(plan, indent=2) + '\n')
        temporary.replace(self.plan)

    def command(self, name, arguments, **kwargs):
        self.save(stage=name, command=list(map(str, arguments)))
        with (self.base / f'{name}.log').open('a') as stream:
            subprocess.run(list(map(str, arguments)), check=True, stdout=stream,
                           stderr=subprocess.STDOUT, **kwargs)

    def run(self):
        while not third_stage_ready(json.loads(self.plan.read_text())):
            time.sleep(30)
        previous = json.loads((self.base / '03-copy-attribution/analysis/report-status.json').read_text())
        if (previous['acquisition_status'] != 'complete' or previous['completed_cases'] != 24
                or previous.get('profile_attribution_validated') is not True):
            raise RuntimeError('Experiment3 A/B and profiling report is incomplete')
        revision = subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip()
        dirty = subprocess.check_output(['git', '-C', str(ROOT), 'status', '--porcelain'], text=True).strip()
        if revision != self.args.git_sha or dirty:
            raise RuntimeError('Matched checkout is dirty or changed revision')
        # setup.sh owns the shared lock itself; never wrap it in another flock.
        self.command('04-baseline-offline-build', [
            'runuser', '-u', self.args.build_user, '--', 'env',
            f'ONVM_AFXDP_BUILD_ROOT={self.args.baseline}', 'taskset', '-c', '0',
            'bash', ROOT / 'bench/baselines/onvm_af_xdp/setup.sh'], cwd=ROOT)
        with self.args.hardware_lock.open('rb') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            for action in ('build', 'test'):
                self.command('04-manager-offline-' + action, [
                    'runuser', '-u', self.args.build_user, '--', 'env', f'RTE_SDK={self.args.sdk}',
                    'taskset', '-c', '0', 'make', action], cwd=ROOT)
            self.command('04-review-tests', ['python3', '-m', 'unittest', 'discover',
                         '-s', 'bench/review', '-p', 'test_*.py'], cwd=ROOT)
            self.command('04-harness-tests', ['bash', 'bench/tests/run_measurement_tests.sh'], cwd=ROOT)
        self.mark('qualifying', subset='stock-kernel-matched', review_item_complete=False,
                  pending_components=['real-FLASH', 'AF_XDP-US'])
        acquisition = ['python3', ROOT / 'bench/review/matched_baselines.py',
                       '--output', self.output, '--generator', self.base / '01-loss-load/inputs/bench_capacitygen',
                       '--baseline', self.args.baseline, '--implementation-sdk', self.args.sdk]
        self.command('04-qualification', acquisition + ['--qualify-only'])
        if json.loads((self.output / 'campaign-status.json').read_text())['status'] != 'qualified':
            raise RuntimeError('Matched endpoint hardware qualification did not pass')
        environment = dict(os.environ, OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1',
                           MPLCONFIGDIR='/tmp/full-eval-matplotlib')
        report = [self.args.analysis_python, ROOT / 'bench/review/report_matched_baselines.py', self.output,
                  '--hardware-lock', self.args.hardware_lock]
        with self.args.hardware_lock.open('rb') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.command('04-independent-endpoint-audit', report + ['--qualifications-only'], env=environment)
        qualified = json.loads((self.output / 'analysis/qualification-status.json').read_text())
        if qualified['qualified_points'] != 16 or qualified['review_item_4_complete'] is not False:
            raise RuntimeError('Matched independent endpoint audit is incomplete')
        self.mark('active', subset='stock-kernel-matched', review_item_complete=False)
        self.command('04-subset-acquisition', acquisition)
        self.command('04-independent-subset-report', report + ['--plots'], env=environment)
        result = json.loads((self.output / 'analysis/report-status.json').read_text())
        if (result['acquisition_status'] != 'complete' or result['completed_cases'] != 32
                or result['review_item_4_complete'] is not False
                or set(result['excluded_components']) != {'real-FLASH', 'AF_XDP-US'}):
            raise RuntimeError('Matched subset report is incomplete or hides outstanding baselines')
        self.mark('partially-measured', completed_subset_cases=32, review_item_complete=False,
                  report=str(self.output / 'analysis/report-status.json'),
                  pdr_not_demonstrated=result.get('pdr_not_demonstrated', []),
                  source_limited_cases=result.get('source_limited_cases', []),
                  pending_components=result['excluded_components'])
        self.save(stage='matched-stock-kernel-subset-reported',
                  next_work='Real FLASH kernel prerequisite and AF_XDP-US qualification remain',
                  overall_task_complete=False, review_item_4_complete=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', type=Path, required=True)
    parser.add_argument('--hardware-lock', type=Path, required=True)
    parser.add_argument('--analysis-python', type=Path, required=True)
    parser.add_argument('--sdk', type=Path, required=True)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--build-user', required=True)
    parser.add_argument('--git-sha', required=True)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('root required')
    os.sched_setaffinity(0, {0})
    driver = Driver(args)
    try:
        driver.run()
    except Exception as exc:
        driver.save(stage='stopped', error=str(exc), overall_task_complete=False, review_item_4_complete=False)
        raise


if __name__ == '__main__':
    main()
