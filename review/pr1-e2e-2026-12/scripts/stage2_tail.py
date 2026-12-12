#!/usr/bin/python3 -I
"""Finish review stage 2 exactly as EVAL's continue_first_stages.py does after
its '02-acquisition' step, without its build/test/qualification steps (those
already ran on 3-4 December; re-running them could change frozen inputs).

Waits for the resumed chains.py controller to stop, then:
  1. runs report_chains.py --plots --hardware-lock (same command, env and log name),
  2. requires report-status acquisition_status == complete and completed_cases == 22,
  3. marks stage 02 in experiment-plan.json with the same fields and rules,
  4. records the boundary in continuation-status.json.
Any other outcome is recorded as needs-inspection and nothing is marked.
Run as root on CPU0, like the original driver.
"""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import time

ROOT = Path('/home/raj.modi/Afxdp_path_manager')
EVAL = ROOT / 'bench/.build/pr1-full-evaluation'
BASE = ROOT / 'bench/results/review-full-20261203'
SECOND = BASE / '02-chain-length'
LOCK = ROOT / 'bench/results/.paper-hardware.lock'
ANALYSIS_PY = ROOT / 'bench/.build/review-analysis-venv/bin/python'
STATUS = Path('/var/lib/pr1-e2e/stage2-tail-status.json')


def read(path):
    return json.loads(path.read_text())


def write_atomic(path, data):
    temporary = path.with_suffix('.pending')
    temporary.write_text(json.dumps(data, indent=2) + '\n')
    temporary.replace(path)


def note(**fields):
    state = read(STATUS) if STATUS.exists() else {'pid': os.getpid()}
    state.update(fields, updated_utc=datetime.now(timezone.utc).isoformat())
    write_atomic(STATUS, state)


def mark_experiment(number, status, **details):
    path = BASE / 'experiment-plan.json'
    plan = read(path)
    matches = [stage for stage in plan['stages'] if stage['id'] == number]
    if len(matches) != 1:
        raise RuntimeError('Experiment plan identity mismatch')
    matches[0].update(status=status, **details)
    write_atomic(path, plan)


def main():
    if os.geteuid() != 0:
        raise SystemExit('root required')
    os.sched_setaffinity(0, {0})
    note(stage='waiting-for-chain-acquisition')
    while True:
        state = read(SECOND / 'campaign-status.json')
        if state['status'] != 'running':
            break
        note(stage='waiting-for-chain-acquisition', completed_cases=len(state.get('cases', {})))
        time.sleep(60)
    if state['status'] != 'complete' or len(state.get('cases', {})) != 22:
        note(stage='needs-inspection', chain_status=state['status'],
             completed_cases=len(state.get('cases', {})), error=state.get('error'))
        return 1
    environment = dict(os.environ, OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1',
                       MPLCONFIGDIR='/tmp/full-eval-matplotlib')
    command = [str(ANALYSIS_PY), str(EVAL / 'bench/review/report_chains.py'), str(SECOND), '--plots',
               '--hardware-lock', str(LOCK)]
    note(stage='02-validated-report', command=command)
    with (BASE / '02-validated-report.log').open('a') as stream:
        subprocess.run(command, check=True, stdout=stream, stderr=subprocess.STDOUT, env=environment)
    report = read(SECOND / 'analysis/report-status.json')
    if report['acquisition_status'] != 'complete' or report['completed_cases'] != 22:
        note(stage='needs-inspection', error='Experiment 2 independent report is incomplete', report=report)
        return 1
    second_state = read(SECOND / 'campaign-status.json')
    missing_pdr = [key for key, case in second_state['cases'].items() if case['pdr']['rate_pps'] is None]
    source_limited = [key for key, case in second_state['cases'].items() if
                      case['pdr']['survey'].get('source_limited') or
                      case['pdr'].get('confirmation_upper_kind') == 'source_censored']
    mark_experiment('02', 'measured-with-limitations' if missing_pdr or source_limited else 'measured',
                    completed_cases=22, pdr_not_demonstrated=missing_pdr,
                    source_limited_cases=source_limited,
                    report=str(SECOND / 'analysis/report-status.json'))
    continuation = BASE / 'continuation-status.json'
    cstate = read(continuation)
    cstate.update(stage='experiments-1-and-2-reported', next_experiment='03', overall_task_complete=False,
                  error=None, resumed_after_handover_by='raj.modi end-to-end review (stage2_tail.py)',
                  note='Experiments 3 onward still require work. This is not full review completion.',
                  updated_utc=datetime.now(timezone.utc).isoformat())
    write_atomic(continuation, cstate)
    note(stage='stage-02-marked', missing_pdr=missing_pdr, source_limited=source_limited)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        note(stage='needs-inspection', error=repr(exc))
        raise
