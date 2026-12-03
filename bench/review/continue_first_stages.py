#!/usr/bin/env python3
"""Continue review stages 1 and 2 serially, with strict boundary validation.

Stage 1 is already running under its frozen controller. This driver waits for
completion, validates its full report, rebuilds the committed chain extension
off the measurement interval, then qualifies and measures stage 2. A stopped
stage 1 remains waiting for inspection; later stages are never skipped or
reported complete by this driver.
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


def read(path):
    return json.loads(path.read_text())


class Driver:
    def __init__(self, args):
        self.args = args
        self.base = args.base.resolve()
        self.first = self.base / '01-loss-load'
        self.second = self.base / '02-chain-length'
        self.lock = args.hardware_lock.resolve()
        self.state = {'overall_task_complete': False, 'stage': 'waiting-for-experiment-1',
                      'error': None, 'pid': os.getpid(), 'expected_chain_git_sha': args.chain_git_sha}
        self.save()

    def save(self, **updates):
        self.state.update(updates, updated_utc=datetime.now(timezone.utc).isoformat())
        path = self.base / 'continuation-status.json'
        temporary = path.with_suffix('.pending')
        temporary.write_text(json.dumps(self.state, indent=2) + '\n')
        temporary.replace(path)

    def command(self, name, arguments, **kwargs):
        self.save(stage=name, command=list(map(str, arguments)))
        with (self.base / f'{name}.log').open('a') as stream:
            subprocess.run(list(map(str, arguments)), check=True, stdout=stream,
                           stderr=subprocess.STDOUT, **kwargs)

    def mark_experiment(self, number, status, **details):
        path = self.base / 'experiment-plan.json'
        plan = read(path)
        matches = [stage for stage in plan['stages'] if stage['id'] == number]
        if len(matches) != 1:
            raise RuntimeError('Experiment plan identity mismatch')
        matches[0].update(status=status, **details)
        temporary = path.with_suffix('.pending')
        temporary.write_text(json.dumps(plan, indent=2) + '\n')
        temporary.replace(path)

    def run(self):
        # No expensive analysis or compilation occurs until acquisition is
        # complete and its hardware lock is available.
        while True:
            state = read(self.first / 'campaign-status.json')
            if state['status'] == 'complete':
                if len(state['cases']) != 32:
                    raise RuntimeError('Experiment 1 claims completion without 32 cases')
                break
            self.save(stage='waiting-for-experiment-1', acquisition_status=state['status'],
                      completed_first_cases=len(state['cases']),
                      acquisition_error=state.get('error'))
            time.sleep(30)
        with self.lock.open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            # Lock is intentionally held while compiling. It is released
            # before reporters/controllers, which acquire the same lock.
            revision = subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip()
            if revision != self.args.chain_git_sha:
                raise RuntimeError('Prepared chain checkout revision changed')
            if subprocess.check_output(['git', '-C', str(ROOT), 'status', '--porcelain'], text=True).strip():
                raise RuntimeError('Prepared chain checkout is dirty')
            self.command('02-offline-build', [
                'runuser', '-u', self.args.build_user, '--', 'env',
                f'RTE_SDK={self.args.sdk}', 'taskset', '-c', '0', 'make', 'build'], cwd=ROOT)
            self.command('02-offline-tests', [
                'runuser', '-u', self.args.build_user, '--', 'env',
                f'RTE_SDK={self.args.sdk}', 'taskset', '-c', '0', 'make', 'test'], cwd=ROOT)
        environment = dict(os.environ, OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1',
                           MPLCONFIGDIR='/tmp/full-eval-matplotlib')
        self.command('01-validated-report', [self.args.analysis_python,
                     ROOT / 'bench/review/report_ndrpdr.py', self.first, '--cdfs',
                     '--hardware-lock', self.lock], env=environment)
        report = read(self.first / 'analysis/report-status.json')
        if report['acquisition_status'] != 'complete' or report['completed_size_cases'] != 32:
            raise RuntimeError('Experiment 1 independent report is incomplete')
        first_state = read(self.first / 'campaign-status.json')
        missing_ndr = [key for key, case in first_state['cases'].items() if case['ndr']['rate_pps'] is None]
        missing_pdr = [key for key, case in first_state['cases'].items() if case['pdr']['rate_pps'] is None]
        source_limited = [key for key, case in first_state['cases'].items() if any(
            case[phase]['survey'].get('source_limited') or
            case[phase].get('confirmation_upper_kind') == 'source_censored' for phase in ('ndr', 'pdr'))]
        self.mark_experiment('01', 'measured-with-limitations' if missing_ndr or missing_pdr or source_limited else 'measured',
                             completed_cases=32, ndr_not_demonstrated=missing_ndr,
                             pdr_not_demonstrated=missing_pdr, source_limited_cases=source_limited,
                             report=str(self.first / 'analysis/report-status.json'))
        self.mark_experiment('02', 'qualifying')
        command = ['python3', ROOT / 'bench/review/chains.py', '--output', self.second,
                   '--generator', self.first / 'inputs/bench_capacitygen']
        self.command('02-qualification', command + ['--qualify-only'])
        if read(self.second / 'campaign-status.json')['status'] != 'qualified':
            raise RuntimeError('Experiment 2 endpoint qualification did not pass')
        self.mark_experiment('02', 'active')
        self.command('02-acquisition', command)
        self.command('02-validated-report', [self.args.analysis_python,
                     ROOT / 'bench/review/report_chains.py', self.second, '--plots',
                     '--hardware-lock', self.lock], env=environment)
        report = read(self.second / 'analysis/report-status.json')
        if report['acquisition_status'] != 'complete' or report['completed_cases'] != 46:
            raise RuntimeError('Experiment 2 independent report is incomplete')
        second_state = read(self.second / 'campaign-status.json')
        missing_pdr = [key for key, case in second_state['cases'].items() if case['pdr']['rate_pps'] is None]
        source_limited = [key for key, case in second_state['cases'].items() if
                          case['pdr']['survey'].get('source_limited') or
                          case['pdr'].get('confirmation_upper_kind') == 'source_censored']
        self.mark_experiment('02', 'measured-with-limitations' if missing_pdr or source_limited else 'measured',
                             completed_cases=46, pdr_not_demonstrated=missing_pdr,
                             source_limited_cases=source_limited,
                             report=str(self.second / 'analysis/report-status.json'))
        self.save(stage='experiments-1-and-2-reported', next_experiment='03',
                  overall_task_complete=False,
                  note='Experiments 3 onward still require work. This is not full review completion.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', type=Path, required=True)
    parser.add_argument('--hardware-lock', type=Path, required=True)
    parser.add_argument('--analysis-python', type=Path, required=True)
    parser.add_argument('--sdk', type=Path, required=True)
    parser.add_argument('--build-user', required=True)
    parser.add_argument('--chain-git-sha', required=True)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('root required for the already authorized hardware sequence')
    results = (ROOT / 'bench/results').resolve()
    if results not in args.base.resolve().parents:
        parser.error('base must be under this benchmark results root')
    if args.hardware_lock.resolve() != results / '.paper-hardware.lock':
        parser.error('use the existing shared benchmark hardware lock')
    os.sched_setaffinity(0, {0})
    # A second continuation driver must not race the first one between the
    # independent hardware stages. This lock is separate from the hardware lock.
    with (args.base / '.continuation.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        driver = Driver(args)
        try:
            driver.run()
        except BaseException as exc:
            driver.save(stage='needs-inspection', error=str(exc), overall_task_complete=False)
            raise


if __name__ == '__main__':
    main()
