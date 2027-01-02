#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""The same failure on XPM and on the dedicated adapter, in one session.

The process with the chain's first ONVM NF ends by SIGTERM or by SIGKILL, 9 s
into 30 s of traffic. It holds no native function in either system. Systems:

  xpm                 the manager detects the exit, reclaims and restarts
  adapter-stock       the stock manager; this script starts a replacement
                      100 ms after the signal
  adapter-supervised  as adapter-stock, and nf_supervisor reports the exit to
                      the stock manager, which then runs its own cleanup

A replacement on the stock manager gets an unused instance ID. The manager keeps
the rings of an ID, and exits when it has to create them a second time. An NF
that receives SIGTERM reports its own stop, so the supervisor adds nothing there.

--polling runs another set of cases: XPM against adapter-polling, the adapter with a
manager and forwarding NF that read their control messages as often as XPM
(setup_fastpoll.sh), a supervisor for SIGKILL, and a replacement after 10 ms.

Trials with a missing process always end as failed. What counts as evidence is
the receive series, the supervisor's log, XPM's recovery audit, and a verified
cleanup. Report the result whatever it is.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import random
import signal
import subprocess
import sys
import threading
import time

from interleaved import ndr
from paths import HARNESS, hardware_lock
from run_adapter_crash import receive_series, start_ticks, victim, without_instance
from run_c1 import recovery_audit, target_owned
from run_egress_inline import REDIRECT, VARIANT
from run_same_program import Repeating

sys.path.insert(0, str(HARNESS / 'bench/review'))
from adapter_plan import plan
from nfkill_timeline import analyze_point
sys.path.insert(0, str(HARNESS / 'bench/baselines/onvm_native_adapter'))
import build_record

RATE_PPS, SECONDS, KILL_AFTER_S, REPLACE_AFTER_S = 1_000_000, 30, 9, .1
SERVICE, NEW_INSTANCE = 1, 5             # the chain uses instances 1 to 4
SUPERVISOR = HARNESS / 'bench/baselines/onvm_supervisor/build/nf_supervisor'
SUPERVISOR_CPU = 29                      # idle in the adapter's placement
CASES = [('xpm', 'SIGTERM'), ('xpm', 'SIGKILL'), ('adapter-stock', 'SIGTERM'), ('adapter-stock', 'SIGKILL'),
         ('adapter-supervised', 'SIGKILL')]
POLLING_CASES = [(system, name) for system in ('xpm', 'adapter-polling') for name in ('SIGTERM', 'SIGKILL')]
POLLING_REPLACE_AFTER_S = .01             # XPM's manager looks for exits every 10 ms


def with_instance(command, instance):
    """The NF's command under another instance ID, given before the NF's own arguments."""
    command = without_instance(command)
    position = command.index(b'--') + 1
    return command[:position] + [b'-n', str(instance).encode()] + command[position:]


def supervisor_command(command, mode, pid):
    """The supervisor joins the NF's DPDK processes with the NF's own EAL options."""
    eal = command[1:command.index(b'--')]
    eal[eal.index(b'-l') + 1] = str(SUPERVISOR_CPU).encode()
    return [str(SUPERVISOR).encode(), *eal, b'--', mode, str(SERVICE).encode(), str(pid).encode()]


def supervisor_records(path):
    records = []
    for line in path.read_text(errors='replace').splitlines():
        if line.startswith('{"nf_supervisor"'):
            try:
                records.append(json.loads(line))
            except ValueError:
                continue             # the last line can be incomplete
    return records


def register(directory, process, label):
    """Name a process that this script started, so that the cleanup covers it."""
    with (directory / 'raw/state/pids.tsv').open('a') as stream:
        stream.write(f'{process.pid}\t{start_ticks(process.pid)}\t{label}\n')


def end(process):
    if process.poll() is None:
        process.send_signal(signal.SIGINT)
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    return process.returncode


def inject(directory, system, name, binary, finished, record):
    started = []
    try:
        while not (directory / 'generator/start').exists():
            if finished.wait(.02):
                return
        begin = time.monotonic()
        manager = int((directory / 'raw/manager.pid').read_text())
        if system == 'xpm':
            pid, ticks = target_owned(manager, binary, directory / 'raw/state/pids.tsv')
        else:
            pid = victim(directory, SERVICE)
            ticks = start_ticks(pid)
            # taskset and stdbuf replace themselves, so this is the NF's own command.
            command = Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0')[:-1]
            environment = dict(entry.split(b'=', 1) for entry in Path(f'/proc/{pid}/environ').read_bytes().split(b'\0') if b'=' in entry)
            folder, cpus = os.readlink(f'/proc/{pid}/cwd'), sorted(os.sched_getaffinity(pid))
            mode = b'act' if system.startswith(('adapter-supervised', 'adapter-polling')) and name == 'SIGKILL' else b'observe'
            with (directory / 'raw/supervisor.log').open('wb') as log:
                supervisor = subprocess.Popen(supervisor_command(command, mode, pid), env=environment, cwd=folder, stdout=log,
                                              stderr=subprocess.STDOUT, preexec_fn=lambda: os.sched_setaffinity(0, {SUPERVISOR_CPU}))
            started.append(supervisor)
            register(directory, supervisor, 'nf-supervisor')
        if finished.wait(max(0, begin + KILL_AFTER_S - time.monotonic())):
            return
        if system != 'xpm' and not any(row['nf_supervisor'] == 'ready' for row in supervisor_records(directory / 'raw/supervisor.log')):
            raise RuntimeError('The supervisor was not ready before the signal')
        handle = os.pidfd_open(pid)
        if start_ticks(pid) != ticks:
            raise RuntimeError('The process changed before the signal')
        now = time.time_ns()
        signal.pidfd_send_signal(handle, getattr(signal, name))
        os.close(handle)
        ndr.save(directory / 'kill.json', {'pid': pid, 'manager': manager, 'kill_realtime_ns': now, 'signal': name, 'system': system})
        if system != 'xpm':
            time.sleep(POLLING_REPLACE_AFTER_S if system == 'adapter-polling' else REPLACE_AFTER_S)
            command = with_instance(command, NEW_INSTANCE)
            with (directory / 'raw/replacement.log').open('wb') as log:
                replacement = subprocess.Popen(command, env=environment, cwd=folder, stdout=log, stderr=subprocess.STDOUT,
                                               preexec_fn=lambda: os.sched_setaffinity(0, cpus))
            started.append(replacement)
            register(directory, replacement, 'adapter-replacement')
            record['replacement_command'] = [part.decode() for part in command]
        while not (directory / 'generator/measurement-complete').exists() and not finished.wait(.02):
            pass
        try:
            record['manager_ended_during_trial'] = Path(f'/proc/{manager}/stat').read_text().rsplit(')', 1)[1].split()[0] == 'Z'
        except OSError:
            record['manager_ended_during_trial'] = True
        if system != 'xpm':
            record['replacement_ended_during_trial'] = replacement.poll() is not None
    except Exception as error:
        record['error'] = repr(error)
    finally:
        for process in reversed(started):
            record.setdefault('exit_codes', []).append(end(process))


def pool_change(records, kill_ns, end_ns):
    """Buffers in use before the signal and before the traffic ends, at the same load."""
    def median(first, last):
        used = sorted(row['in_use'] for row in records if row['nf_supervisor'] == 'pool' and first <= row['realtime_ns'] < last)
        return used[len(used) // 2] if used else None
    return {'buffers_in_use_before': median(kill_ns - 3_000_000_000, kill_ns),
            'buffers_in_use_after': median(end_ns - 5_000_000_000, end_ns)}


def outcome(directory, system, record):
    kill = json.loads((directory / 'kill.json').read_text())
    kill_ns = kill['kill_realtime_ns']
    series = receive_series(directory, kill_ns)
    trial = analyze_point(directory)
    # The series ends with the traffic, so a gap that lasts until then is no recovery.
    resumed = series['delivered_share_last_10s'] > .99 * series['delivered_share_before']
    row = {'resumed': resumed, 'gap_ms': trial.get('gap_ms') if resumed else None,
           'packets_lost_in_gap': trial.get('gap_lost_packets') if resumed else None,
           'timeline_ms': {key: trial.get(key) for key in ('detection_ms', 'reclaim_ms', 'restart_to_ready_ms', 'kill_to_first_packet_ms')},
           **series, 'manager_ended_during_trial': record['manager_ended_during_trial']}
    if system != 'xpm':
        records = supervisor_records(directory / 'raw/supervisor.log')
        seen = {name: next((item['realtime_ns'] for item in records if item['nf_supervisor'] == name), None) for name in ('exit', 'stop_sent')}
        cleaned = next((item['realtime_ns'] for item in records if item['nf_supervisor'] == 'pool' and item['status'] == 4), None)
        row.update(pool_change(records, kill_ns, kill_ns + int(series['seconds_after_kill'] * 1e9)), replacement_ended_during_trial=record['replacement_ended_during_trial'],
                   exit_seen_after_ms=(seen['exit'] - kill_ns) / 1e6 if seen['exit'] else None,
                   stop_sent=any(item['nf_supervisor'] == 'stop_sent' and item['ok'] for item in records),
                   manager_cleaned_up_after_ms=(cleaned - kill_ns) / 1e6 if cleaned else None,
                   replacement_log_tail=(directory / 'raw/replacement.log').read_text(errors='replace')[-600:])
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ('output', 'inputs', 'profile', 'baseline', 'implementation', 'predictions'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--polling', action='store_true', help='XPM against the adapter with equal polling intervals')
    parser.add_argument('--repetitions', type=int, default=5)
    parser.add_argument('--qualify-only', action='store_true')
    args = parser.parse_args()
    os.sched_setaffinity(0, {0})
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, ndr.stop)
    evidence = build_record.verify(args.baseline)
    placement = plan('dedicated')
    if SUPERVISOR_CPU in placement['roles'].values():
        parser.error('the supervisor CPU already has a role')
    series = {'BENCH_RX_SERIES': '1', 'BENCH_RX_SERIES_INTERVAL_MS': '10', 'BENCH_EXPECTED_NF_EXIT': '1'}
    adapter = (placement['variant'], series | {
        'BENCH_IMPLEMENTATION_ROOT': str(HARNESS), 'ONVM_AFXDP_BUILD_ROOT': str(args.baseline),
        'BENCH_ONVM_AFXDP_PMD': 'fixed', 'BENCH_REQUIRE_ZERO_COPY_AUDIT': '0'})
    systems = {'xpm': (VARIANT, series | REDIRECT | {'BENCH_IMPLEMENTATION_ROOT': str(args.implementation),
                                                     'BENCH_REQUIRE_ZERO_COPY_AUDIT': '1', 'BENCH_CROSSING_COPY': '0'}),
               'adapter-stock': adapter, 'adapter-supervised': adapter}
    if args.polling:
        systems = {'xpm': systems['xpm'], 'adapter-polling': (adapter[0], adapter[1] | {'BENCH_ONVM_AFXDP_PMD': 'fixed-fastpoll'})}
    cases = POLLING_CASES if args.polling else CASES
    binary = (args.implementation / 'examples/simple_forward/build/simple_forward').resolve()
    rng = random.Random(20261230 if args.polling else 20261229)
    trials = []
    for repeat in range(1, args.repetitions + 1):
        rng.shuffle(cases)
        trials += [(case, repeat) for case in cases]
    if args.qualify_only:
        trials = [(('xpm', 'SIGKILL'), 1), (('adapter-polling' if args.polling else 'adapter-supervised', 'SIGKILL'), 1)]
    with hardware_lock():
        run = Repeating(args.output, args.inputs, args.profile, {
            'experiment': 'matched-crash-polling' if args.polling else 'matched-crash', 'kernel': platform.release(), 'rate_pps': RATE_PPS, 'frame_bytes': 64, 'seconds': SECONDS,
            'kill_after_seconds': KILL_AFTER_S, 'replace_after_seconds': POLLING_REPLACE_AFTER_S if args.polling else REPLACE_AFTER_S, 'cases': sorted(cases), 'systems': systems,
            'supervisor_cpu': SUPERVISOR_CPU, 'replacement_instance': NEW_INSTANCE, 'adapter_build': evidence,
            'placement': placement, 'predictions_sha256': ndr.digest(args.predictions)})
        run.freeze(args.predictions, SUPERVISOR, binary, Path(evidence['nf']), Path(__file__).resolve())
        rows = []
        for (system, name), repeat in trials:
            variant, environment = systems[system]
            label = f'{system}-{name.lower()}'
            directory = args.output / f'{len(run.rows) + 1:03d}-{label}-b64-{RATE_PPS}-r{repeat}'
            finished, record, result = threading.Event(), {}, {}
            injector = threading.Thread(target=inject, args=(directory, system, name, binary, finished, record), daemon=True)
            injector.start()
            try:
                result = super(Repeating, run).point(variant, 64, RATE_PPS, SECONDS, label, repeat, environment, capture_fault=True)
            except (RuntimeError, FileNotFoundError, ndr.SourceCensored) as error:
                record['trial_error'] = repr(error)
            finally:
                finished.set()
                injector.join(timeout=20)
            ndr.save(directory / 'crash.json', record)
            cleanup = json.loads((directory / 'cleanup-followup.json').read_text())
            if any(item['status'] not in ('removed', 'absent') for item in cleanup):
                raise RuntimeError(f'Cleanup is not verified in {directory}')
            if 'error' in record or not (directory / 'kill.json').is_file():
                raise RuntimeError(f'No verified signal in {directory}: {record}')
            row = {'system': system, 'signal': name, 'repeat': repeat, 'path': str(directory), **outcome(directory, system, record)}
            if system == 'xpm':
                audit = recovery_audit(directory, result, variant)
                row.update(recovery_verified=audit['verified'], frame_audit=audit['frame_accounting'])
            rows.append(row)
            ndr.save(args.output / 'trials.json', rows)
            if args.qualify_only and not row['resumed'] and system == 'xpm':
                raise RuntimeError(f'XPM did not resume in {directory}')


if __name__ == '__main__':
    main()
