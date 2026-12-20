#!/usr/bin/env python3
"""Run experiment 3 only after the four-NF sweep has a validated report."""

import argparse
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import subprocess
import time

ROOT = Path(__file__).resolve().parents[2]


def second_stage_ready(plan):
    matches = [stage for stage in plan['stages'] if stage['id'] == '02']
    if len(matches) != 1:
        raise ValueError('Experiment 2 plan entry missing or duplicated')
    stage = matches[0]
    return stage['status'] in ('measured', 'measured-with-limitations') and stage.get('completed_cases') == 22


class Driver:
    def __init__(self, args):
        self.args = args
        self.base = args.base.resolve()
        self.output = self.base / '03-copy-attribution'
        self.plan = self.base / 'experiment-plan.json'
        self.state = {'pid': os.getpid(), 'stage': 'waiting-for-experiment-2',
                      'overall_task_complete': False, 'error': None,
                      'expected_git_sha': args.git_sha}
        self.save()

    def save(self, **updates):
        self.state.update(updates, updated_utc=datetime.now(timezone.utc).isoformat())
        path = self.base / 'profiling-continuation-status.json'
        temporary = path.with_suffix('.pending')
        temporary.write_text(json.dumps(self.state, indent=2) + '\n')
        temporary.replace(path)

    def mark(self, status, **updates):
        plan = json.loads(self.plan.read_text())
        matches = [stage for stage in plan['stages'] if stage['id'] == '03']
        if len(matches) != 1:
            raise ValueError('Experiment 3 plan entry missing or duplicated')
        matches[0].update(status=status, **updates)
        temporary = self.plan.with_suffix('.pending')
        temporary.write_text(json.dumps(plan, indent=2) + '\n')
        temporary.replace(self.plan)

    def command(self, name, arguments, **kwargs):
        self.save(stage=name, command=list(map(str, arguments)))
        with (self.base / f'{name}.log').open('a') as stream:
            subprocess.run(list(map(str, arguments)), check=True, stdout=stream,
                           stderr=subprocess.STDOUT, **kwargs)

    def run(self):
        while not second_stage_ready(json.loads(self.plan.read_text())):
            time.sleep(30)
        second = json.loads((self.base / '02-chain-length/analysis/report-status.json').read_text())
        if second['acquisition_status'] != 'complete' or second['completed_cases'] != 22:
            raise RuntimeError('Experiment 2 independent report does not confirm completion')
        revision = subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip()
        if revision != self.args.git_sha:
            raise RuntimeError('Copy profiling checkout revision changed')
        if subprocess.check_output(['git', '-C', str(ROOT), 'status', '--porcelain'], text=True).strip():
            raise RuntimeError('Copy profiling checkout is dirty')
        # Pure software checks also run with the hardware lock held so that
        # no expensive analysis can overlap a different acquisition.
        with self.args.hardware_lock.open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.command('03-review-tests', ['python3', '-m', 'unittest', 'discover',
                         '-s', 'bench/review', '-p', 'test_*.py'], cwd=ROOT)
            self.command('03-harness-tests', ['bash', 'bench/tests/run_measurement_tests.sh'], cwd=ROOT)
        self.mark('qualifying')
        first = self.base / '01-loss-load/inputs'
        acquisition = ['python3', ROOT / 'bench/review/copy_profiles.py', '--output', self.output,
                       '--copy-root', self.args.copy_root, '--zero-root', self.args.zero_root,
                       '--generator', first / 'bench_capacitygen', '--config', first / 'standalone.env']
        self.command('03-qualification', acquisition + ['--qualify-only'])
        if json.loads((self.output / 'campaign-status.json').read_text())['status'] != 'qualified':
            raise RuntimeError('Copy/profile endpoint qualification failed')
        environment = dict(os.environ, OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1',
                           MPLCONFIGDIR='/tmp/full-eval-matplotlib')
        report = [self.args.analysis_python, ROOT / 'bench/review/report_copy_profiles.py',
                  self.output, '--hardware-lock', self.args.hardware_lock]
        self.command('03-qualified-profile-audit', report + ['--qualifications-only'], env=environment)
        self.mark('active')
        self.command('03-acquisition', acquisition)
        self.command('03-validated-report', report + ['--profiles'], env=environment)
        result = json.loads((self.output / 'analysis/report-status.json').read_text())
        if result['acquisition_status'] != 'complete' or result['completed_cases'] != 24 or not result['profile_attribution_validated']:
            raise RuntimeError('Independent copy A/B or attribution report incomplete')
        self.mark('measured', completed_cases=24, report=str(self.output / 'analysis/report-status.json'))
        self.save(stage='experiment-3-reported', next_experiment='04', overall_task_complete=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', type=Path, required=True)
    parser.add_argument('--hardware-lock', type=Path, required=True)
    parser.add_argument('--analysis-python', type=Path, required=True)
    parser.add_argument('--copy-root', type=Path, required=True)
    parser.add_argument('--zero-root', type=Path, required=True)
    parser.add_argument('--git-sha', required=True)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('root required for the authorized hardware sequence')
    results = (ROOT / 'bench/results').resolve()
    if results not in args.base.resolve().parents or args.hardware_lock.resolve() != results / '.paper-hardware.lock':
        parser.error('use this repository benchmark results root and the existing shared hardware lock')
    os.sched_setaffinity(0, {0})
    with (args.base / '.profiling-continuation.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        driver = Driver(args)
        try:
            driver.run()
        except BaseException as exc:
            driver.save(stage='needs-inspection', error=str(exc), overall_task_complete=False)
            raise


if __name__ == '__main__':
    main()
