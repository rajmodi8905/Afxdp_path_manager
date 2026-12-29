#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Single-kind chains against FLASH and OpenNetVM with matching XDP programs.

FLASH and the DPDK AF_XDP driver attach the default redirect program of their
XDP library, which never reads the frame. XPM attaches a classifier by default,
which reads the headers and can pass traffic to the kernel. This comparison adds
XPM with its redirect-only program and keeps the classifier as a third system,
all interleaved in one session. The program attached to the port is dumped
during the qualification of every system.
"""
import argparse
import json
import os
from pathlib import Path
import random
import re
import signal
import subprocess
import threading
import time

from interleaved import BoundedSeries, confirm, ndr
import sys
from paths import HARNESS, hardware_lock

sys.path.insert(0, str(HARNESS / 'bench/review'))
from matched_baselines import point_environment
from matched_plan import plan

GROUPS = {'native-1nf': ('native', 1), 'onvm-1nf': ('onvm', 1), 'onvm-4nf': ('onvm', 4)}
NO_HUGEPAGES = 'RuntimeError: generator-local hugepages unavailable'
ATTEMPTS = 4


class Repeating(BoundedSeries):
    """Repeat trials that end for a reason unrelated to their offered rate."""

    def unrelated(self, started):
        row = self.rows[-1]
        path = Path(row['path'])
        log_path, cleanup = path / 'point.log', path / 'cleanup-followup.json'
        if not log_path.is_file() or not cleanup.is_file():
            return None
        if any(item['status'] not in ('removed', 'absent') for item in json.loads(cleanup.read_text())):
            return None
        log = log_path.read_text(errors='replace')
        if NO_HUGEPAGES in log and not any((path / 'generator').iterdir()):
            return 'Generator hugepages unavailable; no traffic was sent'
        # OpenNetVM processes 65535 packets when the DPDK 20.05 AF_XDP driver
        # returns -1, and faults. See crash_retry.py.
        # The status is known when the fault comes in the last second of a trial.
        exited = re.search(r'DUT PID (\d+) exited (?:during measurement|with status 139)', log)
        affinity = path / 'raw/paper-thread-affinity.json'
        if exited and affinity.is_file():
            manager = int(exited[1])
            threads = {thread['tid'] for thread in json.loads(affinity.read_text())['dut'] if thread['pid'] == manager}
            kernel = subprocess.run(['journalctl', '-k', '--no-pager', '-o', 'short-iso', '--since', started],
                                    capture_output=True, text=True, check=True).stdout
            if any(' in onvm_mgr[' in line and (fault := re.search(r'\[(\d+)\]: segfault', line))
                   and int(fault[1]) in threads for line in kernel.splitlines()):
                return 'OpenNetVM manager crashed during the trial'
        return None

    def point(self, *args, **kwargs):
        for attempt in range(ATTEMPTS):
            started = subprocess.check_output(['date', '+%Y-%m-%d %H:%M:%S'], text=True).strip()
            count = len(self.rows)
            try:
                return super().point(*args, **kwargs)
            except ndr.StopRequested:
                raise
            except ndr.SourceCensored:
                # All traffic was sent and counted, but a process did not exit in time.
                # The row keeps its state and evidence, for every system alike.
                if attempt == ATTEMPTS - 1 or self.rows[-1].get('evidence_file') != 'shutdown-rejection.json':
                    raise
                print(ndr.now(), 'REPEAT', 'A process did not stop in time', flush=True)
                time.sleep(20)
            except Exception:
                reason = self.unrelated(started) if len(self.rows) > count else None
                if reason is None or attempt == ATTEMPTS - 1:
                    raise
                self.rows[-1].update(status='repeated', reason=reason)
                self.flush()
                print(ndr.now(), 'REPEAT', reason, flush=True)
                time.sleep(20)


def attached_program(interface, stop, found):
    """Dump the first XDP program seen on the port while a trial runs."""
    while not stop.wait(.2):
        listing = subprocess.run(['bpftool', '-j', 'net', 'show', 'dev', interface], capture_output=True, text=True)
        try:
            programs = json.loads(listing.stdout)[0].get('xdp', [])
        except (ValueError, IndexError):
            continue
        captures = []
        for program in programs:
            for command in (('show', 'id', str(program['id'])), ('dump', 'xlated', 'id', str(program['id']))):
                probe = subprocess.run(['bpftool', 'prog', *command], capture_output=True, text=True)
                if probe.returncode == 0:
                    captures.append({'command': command, 'output': probe.stdout})
        if len(captures) == 2 * len(programs) and captures:
            found[:] = captures
            return


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('output', 'inputs', 'profile', 'flash', 'baseline', 'implementation'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--group', choices=GROUPS, required=True)
    parser.add_argument('--sizes', type=int, nargs='+', default=[64, 1024])
    parser.add_argument('--session', type=int, default=1, help='a later session runs in another random order')
    parser.add_argument('--qualify-only', action='store_true')
    args = parser.parse_args()
    os.sched_setaffinity(0, {0})
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, ndr.stop)

    def environment(kind, length):
        values = point_environment(plan(kind, length), args.inputs, args.implementation, args.baseline)
        return {key: value for key, value in values.items() if key.startswith(('BENCH_', 'ONVM_AFXDP_'))
                and key not in ('BENCH_CONFIG', 'BENCH_CAPACITY_GENERATOR')}

    kind, length = GROUPS[args.group]
    chosen = plan(kind, length)
    conditions = {f'xpm-{program}': (chosen['variant'], environment(kind, length) | {'BENCH_XDP_PROG': section})
                  for program, section in (('redirect', 'xdp_redirect_prog'), ('classifier', 'xdp_sock_prog'))}
    if kind == 'native':
        conditions['flash'] = ('flash_vanilla', {
            'FLASH_BUILD_ROOT': str(args.flash), 'BENCH_FLASH_SINGLE_QUEUE_IRQ_CPU': '31', 'BENCH_REQUIRE_ZERO_COPY_AUDIT': '0'})
    else:
        os.environ['BENCH_ONVM_AFXDP_PMD'] = 'fixed'
        conditions['onvm-af-xdp'] = ('upstream_onvm_af_xdp', environment('onvm-af-xdp', length) | {
            'BENCH_REQUIRE_ZERO_COPY_AUDIT': '0'})
    rng = random.Random(f'same-program-{args.group}' + (f'-{args.session}' if args.session > 1 else ''))
    sizes = list(args.sizes)
    rng.shuffle(sizes)
    with hardware_lock():
        run = Repeating(args.output, args.inputs, args.profile, {
            'experiment': 'same-xdp-program', 'group': args.group, 'session': args.session, 'plan': chosen, 'sizes': sizes, 'one_queue': True,
            'pdr_loss_pct': .1, 'conditions': conditions})
        run.freeze(Path(__file__).resolve(), HARNESS / 'bench/manager/native_only/run.sh',
                   HARNESS / 'bench/manager/onvm_only/run.sh')
        if kind == 'native':
            run.freeze(args.flash / 'current/examples/l2fwd/l2fwd', args.flash / 'current/monitor/monitor')
        interface = run.config['DUT_AF_XDP' if kind == 'native' else 'DUT_DPDK']
        for name, (variant, extra) in conditions.items():
            for size in (64, 1024):
                stop, found = threading.Event(), []
                watcher = threading.Thread(target=attached_program, args=(interface, stop, found), daemon=True)
                watcher.start()
                try:
                    # FLASH keeps one frame in short trials, as in earlier
                    # campaigns, so apply the confirmation limit.
                    result = run.point(variant, size, 100_000, 5, f'{name}-qualification', 1, extra)
                finally:
                    stop.set()
                    watcher.join(timeout=5)
                if not ndr.loss_pass(result, .1):
                    raise RuntimeError(f'{name} failed low-load qualification at {size} B')
                if not found:
                    raise RuntimeError(f'{name}: no XDP program was observed on {interface}')
                ndr.save(args.output / f'program-{name}-{size}.json', found)
                path = Path(run.rows[-1]['path'])
                if name.startswith('xpm-'):
                    log = (path / 'raw/manager.log').read_text(errors='replace')
                    if f"XDP Prog:    {extra['BENCH_XDP_PROG']}" not in log:
                        raise RuntimeError(f'{name} did not select its XDP program')
        if args.qualify_only:
            return
        for size in sizes:
            confirm(run, size, conditions, dict.fromkeys(conditions, 3_500_000), rng, 'pdr')


if __name__ == '__main__':
    main()
