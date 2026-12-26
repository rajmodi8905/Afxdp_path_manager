#!/usr/bin/env python3
"""Live, reversible host isolation for a whole benchmark campaign (no reboot).

apply:   turbo/boost off; performance governor and no C-state deeper than C1
         on the measurement CPUs; system.slice, user.slice and init.scope
         confined to the housekeeping CPUs, so desktop sessions, services and
         package timers keep running but never on the measurement CPUs.
restore: puts back exactly what apply recorded. Idempotent.

The campaign itself must run in a slice that is not confined (for example
systemd-run --slice=afxdpbench.slice). Kernel command-line isolation
(isolcpus/nohz_full) is deliberately not used: it needs a reboot.
"""
import argparse
import json
import subprocess
from pathlib import Path

CPU = Path('/sys/devices/system/cpu')
SLICES = ('system.slice', 'user.slice', 'init.scope')


def cpus(text):
    result = set()
    for part in text.split(','):
        lo, _, hi = part.partition('-')
        result.update(range(int(lo), int(hi or lo) + 1))
    return sorted(result)


def write(path, value):
    Path(path).write_text(str(value) + '\n')
    if Path(path).read_text().strip() != str(value):
        raise RuntimeError(f'{path} did not take {value}')


def save(path, state):
    tmp = path.with_name(path.name + '.pending')
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + '\n')
    tmp.replace(path)


def apply(state_path, measure, housekeeping):
    if state_path.exists():
        raise SystemExit(f'refusing: {state_path} exists; restore first')
    state = dict(files={}, slices={}, measure=measure, housekeeping=housekeeping, restored=False)
    save(state_path, state)

    def change(path, value):
        path = Path(path)
        if not path.exists():
            return
        state['files'].setdefault(str(path), path.read_text().strip())
        save(state_path, state)
        write(path, value)

    change(CPU / 'cpufreq/boost', 0)
    for n in cpus(measure):
        change(CPU / f'cpu{n}/cpufreq/scaling_governor', 'performance')
        for directory in sorted((CPU / f'cpu{n}/cpuidle').glob('state*')):
            if int(directory.name[5:]) >= 2:            # keep POLL and C1 only
                change(directory / 'disable', 1)
    for unit in SLICES:
        before = subprocess.run(['systemctl', 'show', '-p', 'AllowedCPUs', '--value', unit],
                                check=True, text=True, capture_output=True).stdout.strip()
        state['slices'][unit] = before
        save(state_path, state)
        subprocess.run(['systemctl', 'set-property', '--runtime', unit,
                        f'AllowedCPUs={housekeeping}'], check=True)
    state['applied'] = True
    save(state_path, state)
    print(json.dumps(state, indent=2, sort_keys=True))


def restore(state_path):
    if not state_path.exists():
        print('nothing to restore')
        return
    state = json.loads(state_path.read_text())
    if state.get('restored'):
        print('already restored')
        return
    errors = []
    for unit, before in state['slices'].items():
        try:
            subprocess.run(['systemctl', 'set-property', '--runtime', unit,
                            f'AllowedCPUs={before}'], check=True)
        except subprocess.CalledProcessError as exc:
            errors.append(f'{unit}: {exc}')
    # systemd does not clear cpuset.cpus when AllowedCPUs is reset to empty, so
    # the slices (and every service and login session in them) stayed confined
    # to the housekeeping CPU after "restore". Re-open them explicitly to the
    # root cgroup's CPUs and check the effective set.
    root_cpus = Path('/sys/fs/cgroup/cpuset.cpus.effective').read_text().strip()
    for unit, before in state['slices'].items():
        cpuset = Path('/sys/fs/cgroup') / unit / 'cpuset.cpus'
        if before or not cpuset.exists():
            continue
        try:
            cpuset.write_text(root_cpus + '\n')
            effective = (cpuset.parent / 'cpuset.cpus.effective').read_text().strip()
            if effective != root_cpus:
                errors.append(f'{unit}: effective CPUs {effective} != {root_cpus}')
        except OSError as exc:
            errors.append(f'{unit}: {exc}')
    for path, value in state['files'].items():
        try:
            write(path, value)
        except (OSError, RuntimeError) as exc:
            errors.append(f'{path}: {exc}')
    if errors:
        raise SystemExit('host isolation restore incomplete: ' + '; '.join(errors))
    state['restored'] = True
    save(state_path, state)
    print('host isolation restored')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('apply', 'restore'))
    parser.add_argument('--state', type=Path, required=True)
    parser.add_argument('--measure', default='1-31')
    parser.add_argument('--housekeeping', default='0')
    args = parser.parse_args()
    if args.action == 'apply':
        apply(args.state, args.measure, args.housekeeping)
    else:
        restore(args.state)


if __name__ == '__main__':
    main()
