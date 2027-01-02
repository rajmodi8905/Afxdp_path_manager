#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Kill one NF of the adapter chains and watch the receiver, as run_c1.py does for XPM.

Stock OpenNetVM has no recovery. So that the comparison is fair, a supervisor
starts the same NF command again 100 ms after the kill, and its outcome is kept.
A trial records the receive counters every 10 ms. The trial itself always ends
as failed, because a process is missing at shutdown. What counts as evidence is
the receive series, the supervisor's log, and a verified cleanup.
"""
import argparse
import csv
import json
import os
from pathlib import Path
import random
import signal
import subprocess
import sys
import threading
import time

from interleaved import ndr
from paths import HARNESS, hardware_lock
from run_same_program import Repeating

sys.path.insert(0, str(HARNESS / 'bench/review'))
from adapter_plan import plan
sys.path.insert(0, str(HARNESS / 'bench/baselines/onvm_native_adapter'))
import build_record

RATE_PPS, SECONDS, KILL_AFTER_S = 1_000_000, 30, 9
# Adapter, killed service, what it hosts
CASES = [('dedicated', 1, 'ONVM NF'), ('dedicated', 3, 'native function'), ('fused', 2, 'ONVM NF and native functions')]


def start_ticks(pid):
    return Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[19]


def victim(directory, service):
    """The registered NF process of this trial, never a process of anyone else."""
    found = []
    for line in (directory / 'raw/state/pids.tsv').read_text().splitlines():
        pid, started, label = line.split('\t')[:3]
        if label == f'adapter-nf-{service}' and start_ticks(pid) == started:
            found.append(int(pid))
    if len(found) != 1:
        raise RuntimeError(f'Expected one registered process for service {service}, saw {len(found)}')
    return found[0]


def without_instance(command):
    """The NF's command without the fixed instance ID, so that the manager assigns a new one."""
    split = command.index(b'--') + 1      # EAL has a -n option of its own
    position = command.index(b'-n', split)
    return command[:position] + command[position + 2:]


def on_core(command, core):
    """The same command on another core. The first -l is the EAL core list."""
    position = command.index(b'-l')
    return command[:position + 1] + [str(core).encode()] + command[position + 2:]


def crash(directory, service, finished, record, new_instance=False, spare_core=None):
    try:
        while not (directory / 'generator/start').exists():
            if finished.wait(.02):
                return
        if finished.wait(KILL_AFTER_S):
            return
        pid = victim(directory, service)
        # taskset and stdbuf replace themselves, so this is the NF's own command.
        command = Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0')[:-1]
        if new_instance:
            command = without_instance(command)
        if spare_core is not None:
            command = on_core(command, spare_core)
        environment = dict(entry.split(b'=', 1) for entry in Path(f'/proc/{pid}/environ').read_bytes().split(b'\0') if b'=' in entry)
        folder, cpus = os.readlink(f'/proc/{pid}/cwd'), sorted(os.sched_getaffinity(pid) if spare_core is None else {spare_core})
        handle = os.pidfd_open(pid)
        record.update(pid=pid, service=service, kill_realtime_ns=time.time_ns(), command=[part.decode() for part in command])
        signal.pidfd_send_signal(handle, signal.SIGKILL)
        os.close(handle)
        time.sleep(.1)
        with (directory / 'raw/supervisor.log').open('wb') as log:
            replacement = subprocess.Popen(command, env=environment, cwd=folder, stdout=log, stderr=subprocess.STDOUT,
                                           preexec_fn=lambda: os.sched_setaffinity(0, cpus))
            record['replacement_pid'] = replacement.pid
            with (directory / 'raw/state/pids.tsv').open('a') as stream:
                stream.write(f'{replacement.pid}\t{start_ticks(replacement.pid)}\tadapter-replacement\n')
            while replacement.poll() is None and not (directory / 'generator/measurement-complete').exists() \
                    and not finished.wait(.05):
                pass
            record['replacement_exited_during_trial'] = replacement.poll() is not None
            if replacement.poll() is None:
                replacement.send_signal(signal.SIGINT)
                try:
                    replacement.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    replacement.kill()
                    replacement.wait(timeout=5)
            record['replacement_exit_code'] = replacement.returncode
    except Exception as error:
        record['error'] = repr(error)


def receive_series(directory, kill_ns):
    rows = [(int(row['realtime_ns']), int(row['measured_offered']), int(row['measured_received']))
            for row in csv.DictReader((directory / 'raw/rx-series.csv').open())]
    end = max(when for when, offered, _ in rows if offered < rows[-1][1])   # last sample while sending

    def window(first, last):
        inside = [row for row in rows if first <= row[0] <= last]
        one, two = inside[0], inside[-1]
        return (two[2] - one[2]) / (two[1] - one[1])
    growing = [when for (when, _, received), (_, _, later) in zip(rows, rows[1:]) if later > received and when > kill_ns]
    return {'delivered_share_before': window(kill_ns - 5_000_000_000, kill_ns - 20_000_000),
            'delivered_share_last_10s': window(end - 10_000_000_000, end),
            'last_delivery_after_kill_ms': (max(growing) - kill_ns) / 1e6 if growing else 0,
            'seconds_after_kill': (end - kill_ns) / 1e9}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('output', 'inputs', 'profile', 'baseline'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--repetitions', type=int, default=3)
    parser.add_argument('--new-instance', action='store_true', help='restart the failed NF under a new instance ID')
    parser.add_argument('--spare-core', type=int, help='restart the failed NF on this core, which the manager also manages')
    parser.add_argument('--qualify-only', action='store_true')
    args = parser.parse_args()
    os.sched_setaffinity(0, {0})
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, ndr.stop)
    evidence = build_record.verify(args.baseline)
    environment = {'BENCH_IMPLEMENTATION_ROOT': str(HARNESS), 'ONVM_AFXDP_BUILD_ROOT': str(args.baseline),
                   'BENCH_ONVM_AFXDP_PMD': 'fixed', 'BENCH_REQUIRE_ZERO_COPY_AUDIT': '0', 'BENCH_RX_SERIES': '1',
                   'BENCH_RX_SERIES_INTERVAL_MS': '10', 'BENCH_EXPECTED_NF_EXIT': '1'}
    if args.spare_core is not None:
        used = {core for mode in ('dedicated', 'fused') for core in plan(mode)['roles'].values()}
        if args.spare_core in used:
            parser.error('the spare core already has a role')
        environment['BENCH_ADAPTER_SPARE_CORE'] = str(args.spare_core)
    trials = [(case, repeat) for case in CASES for repeat in range(1, args.repetitions + 1)]
    random.Random(20261228).shuffle(trials)
    if args.qualify_only:
        trials = [(CASES[0], 1)]
    with hardware_lock():
        run = Repeating(args.output, args.inputs, args.profile, {
            'experiment': 'adapter-crash', 'replacement_instance': 'new' if args.new_instance else 'same',
            'replacement_core': args.spare_core, 'rate_pps': RATE_PPS, 'frame_bytes': 64, 'seconds': SECONDS,
            'kill_after_seconds': KILL_AFTER_S, 'signal': 'SIGKILL', 'restart_after_ms': 100, 'cases': CASES,
            'adapter_build': evidence, 'placements': {mode: plan(mode) for mode in ('dedicated', 'fused')}})
        run.freeze(Path(evidence['nf']), Path(__file__).resolve())
        rows = []
        for (mode, service, hosts), repeat in trials:
            label = f'crash-{mode}-nf{service}'
            directory = args.output / f'{len(run.rows) + 1:03d}-{label}-b64-{RATE_PPS}-r{repeat}'
            finished, record = threading.Event(), {}
            injector = threading.Thread(target=crash, args=(directory, service, finished, record, args.new_instance, args.spare_core), daemon=True)
            injector.start()
            variant = plan(mode)['variant']
            try:
                super(Repeating, run).point(variant, 64, RATE_PPS, SECONDS, label, repeat, environment, capture_fault=True)
            except (RuntimeError, FileNotFoundError) as error:
                record['trial_error'] = repr(error)
            finally:
                finished.set()
                injector.join(timeout=15)
            ndr.save(directory / 'crash.json', record)
            cleanup = json.loads((directory / 'cleanup-followup.json').read_text())
            if any(item['status'] not in ('removed', 'absent') for item in cleanup):
                raise RuntimeError(f'Cleanup is not verified in {directory}')
            if 'kill_realtime_ns' not in record or 'error' in record:
                raise RuntimeError(f'No verified kill in {directory}: {record}')
            rows.append({'adapter': mode, 'service': service, 'hosts': hosts, 'repeat': repeat, 'path': str(directory),
                         'replacement_exited_during_trial': record['replacement_exited_during_trial'],
                         'replacement_exit_code': record['replacement_exit_code'],
                         'replacement_log_tail': (directory / 'raw/supervisor.log').read_text(errors='replace')[-600:],
                         **receive_series(directory, record['kill_realtime_ns'])})
            ndr.save(args.output / 'trials.json', rows)


if __name__ == '__main__':
    main()
