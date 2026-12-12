#!/usr/bin/env python3
"""Run the final paper campaign: matched baselines, loss/load, chain length.

Runs as root inside its own systemd slice (see docs/paper-final-campaign.md),
after bench/common/host_isolation.py apply. Each stage is the existing review
driver, qualified first; a stage that does not complete stops the sequence.
Reports are produced offline afterwards, never during acquisition.
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
STOP = False
CHILD = None


def now():
    return datetime.now(timezone.utc).isoformat()


def stop(*_):
    # Forward at once: wait() is retried after a signal (PEP 475), so the loop below
    # would otherwise not notice STOP until the whole stage had finished.
    global STOP
    STOP = True
    if CHILD is not None and CHILD.poll() is None:
        CHILD.send_signal(signal.SIGTERM)       # drivers stop at a point boundary


def quarantine_unrecorded(output):
    """Move point directories a stopped driver attempted but never recorded out of its way.

    Drivers refuse to resume past such a directory until someone has inspected it. Unattended
    retries keep it, unchanged, under unrecorded-attempts/ (it never becomes measurement data)
    and let the driver measure that point again."""
    campaign = output / 'campaign-status.json'
    recorded = {p['relative'] for p in json.loads(campaign.read_text()).get('points', [])} \
        if campaign.exists() else set()
    moved = []
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    for path in sorted((output / 'points').rglob('*')) if (output / 'points').is_dir() else []:
        if not path.is_dir() or not re.match(r'\d{5}-', path.name):
            continue
        relative = str(path.relative_to(output))
        if relative in recorded:
            continue
        target = output / 'unrecorded-attempts' / f'{relative}.{stamp}'
        target.parent.mkdir(parents=True, exist_ok=True)
        path.rename(target)
        moved.append([relative, str(target.relative_to(output))])
    return moved


def main():
    global CHILD
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', type=Path, required=True)
    parser.add_argument('--generator', type=Path, required=True)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--sdk', type=Path, required=True)
    parser.add_argument('--stages', nargs='+', default=['matched', 'loss-load', 'chains'],
                        choices=['matched', 'loss-load', 'chains'])
    parser.add_argument('--retries', type=int, default=2,
                        help='unattended resumptions of a stopped acquisition per stage')
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('root required')
    base = args.base.resolve()
    if (ROOT / 'bench/results').resolve() not in base.parents:
        parser.error('base must be under bench/results')
    base.mkdir(parents=True, exist_ok=True)
    os.sched_setaffinity(0, {0})
    status_path = base / 'sequence-status.json'
    status = json.loads(status_path.read_text()) if status_path.exists() else {'stages': {}}
    status.update(pid=os.getpid(), updated_utc=now(), harness_git_sha=subprocess.check_output(
        ['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip())

    def save():
        status['updated_utc'] = now()
        tmp = status_path.with_name(status_path.name + '.pending')
        tmp.write_text(json.dumps(status, indent=2, sort_keys=True) + '\n')
        tmp.replace(status_path)

    py = sys.executable
    review = ROOT / 'bench/review'
    stages = {
        'matched': ('04-matched-stock-kernel', True, [py, review / 'matched_baselines.py',
                    '--generator', args.generator, '--baseline', args.baseline,
                    '--implementation-sdk', args.sdk]),
        'loss-load': ('01-loss-load', False, [py, review / 'ndrpdr.py', '--harness-root', ROOT,
                      '--implementation-root', ROOT]),
        'chains': ('02-chain-length', True, [py, review / 'chains.py', '--generator', args.generator]),
    }
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    for name in args.stages:
        directory, separate_qualification, command = stages[name]
        output = base / directory
        record = status['stages'].setdefault(name, {'directory': directory})
        campaign = output / 'campaign-status.json'
        if campaign.exists() and json.loads(campaign.read_text()).get('status') == 'complete':
            record['status'] = 'complete'
            save()
            continue
        command = [str(c) for c in command] + ['--output', str(output)]
        phases = ([('qualification', command + ['--qualify-only'])] if separate_qualification
                  and not (campaign.exists() and json.loads(campaign.read_text()).get('status')
                           in ('qualified', 'running', 'stopped')) else []) + [('acquisition', command)]
        for phase, argv in phases:
            if STOP:
                record['status'] = 'stopped-before-' + phase
                save()
                return 1
            record.update(status=phase, started_utc=now())
            save()
            wanted = 'qualified' if phase == 'qualification' else 'complete'
            attempt = 0
            while True:
                log = (base / f'{directory}-{phase}.log').open('a')
                CHILD = child = subprocess.Popen(argv, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
                if STOP:
                    child.send_signal(signal.SIGTERM)
                code = child.wait()
                CHILD = None
                log.close()
                detail = json.loads(campaign.read_text()) if campaign.exists() else {}
                state = detail.get('status')
                record.update(**{phase + '_exit': code, phase + '_status': state, phase + '_ended_utc': now()})
                save()
                if code == 0 and state == wanted:
                    break
                if STOP or phase != 'acquisition' or attempt >= args.retries:
                    record['status'] = 'failed-' + phase
                    save()
                    return 1
                attempt += 1
                record.setdefault('retries', []).append({
                    'utc': now(), 'exit': code, 'driver_status': state, 'driver_error': detail.get('error'),
                    'moved_aside': quarantine_unrecorded(output)})
                record['status'] = f'{phase}-retry-{attempt}'
                save()
                for _ in range(60):
                    if STOP:
                        break
                    time.sleep(1)
        record['status'] = 'complete'
        save()
    status['status'] = 'complete'
    save()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
