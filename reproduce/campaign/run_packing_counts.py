#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Overloaded rate at frame sizes whose packing count was never measured while the driver copies.

Earlier sizes covered descriptors of 8 and of 10 to 16 segments per frame. The trials
at 100, 136 and 144 bytes (7 and 9 segments) copied too few frames to use. This run
offers 6.0 Mpps, in the shared core layout and in XPM's best one, so that more
transmissions back up. It adds 88 bytes (6 segments), and 128, 224 and 240 bytes as
references. Three 30 s trials per size, in random order. score_packing_counts.py
checks reproduce/inputs/packing-count-predictions.json.
"""
import argparse
import atexit
import csv
import json
import os
from pathlib import Path
import platform
import random
import signal

from interleaved import ndr
from paths import hardware_lock
from run_egress_inline import FLAG, egress, read_flag, set_flag
from run_local_irq import build_record, conditions, interrupt_cpus
from run_same_program import Repeating
from run_xpm_layout import OVERLOAD, core_plan, layout

SECONDS = 30
SIZES = {'best': (88, 112, 136, 144, 128, 224, 240, 1024), 'shared': (136, 144, 128, 240, 1024)}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ('output', 'inputs', 'profile', 'baseline', 'implementation', 'choice', 'predictions'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--repetitions', type=int, default=3)
    parser.add_argument('--qualify-only', action='store_true')
    args = parser.parse_args()
    os.sched_setaffinity(0, {0})
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, ndr.stop)
    build_record.verify(args.baseline)
    variant, shared = conditions(args.implementation, args.baseline)['xpm-remote']
    layouts = {'shared': shared, 'best': shared | layout(json.loads(args.choice.read_text())['moved_worker'])}
    with hardware_lock():
        run = Repeating(args.output, args.inputs, args.profile, {
            'experiment': 'packing-counts', 'kernel': platform.release(), 'one_queue': True, 'flag': FLAG, 'sizes': SIZES,
            'offered_pps': OVERLOAD, 'seconds': SECONDS, 'repetitions': args.repetitions, 'variant': variant, 'systems': layouts,
            'choice_sha256': ndr.digest(args.choice), 'predictions_sha256': ndr.digest(args.predictions)})
        run.freeze(args.predictions, Path(__file__).resolve())
        ports = [run.config['DUT_AF_XDP'], run.config['DUT_DPDK']]
        original = {name: read_flag(name) for name in ports}
        atexit.register(lambda: [set_flag([name], value) for name, value in original.items()])
        set_flag(ports, 'on')

        def check(name):
            environment, directory = layouts[name], Path(run.rows[-1]['path'])
            if interrupt_cpus(directory) != {int(environment['BENCH_DUT_DPDK_IRQ_CPU'])}:
                raise RuntimeError(f'interrupts left the {name} layout')
            if name == 'best' and not all(line in (directory / 'raw/manager.log').read_text(errors='replace') for line in core_plan(environment)):
                raise RuntimeError('the threads left the best layout')

        for name, environment in layouts.items():
            if not ndr.loss_pass(run.point(variant, 88, 100_000, 5, f'{name}-qualification', 1, environment), .1):
                raise RuntimeError(f'{name} failed qualification')
            check(name)
        if args.qualify_only:
            return
        rows, rng = [], random.Random('packing-counts')
        for repeat in range(1, args.repetitions + 1):
            trials = [(name, size) for name, sizes in SIZES.items() for size in sizes]
            rng.shuffle(trials)
            for name, size in trials:
                if any(read_flag(port) != 'on' for port in ports):
                    raise RuntimeError('Driver flag changed outside this experiment')
                try:
                    result = run.point(variant, size, OVERLOAD, SECONDS, f'{name}-saturated', repeat, layouts[name])
                except ndr.SourceCensored:
                    continue
                check(name)
                path = run.rows[-1]['path']
                rows.append({'part': 'sizes', 'system': f'xpm-{name}', 'frame_bytes': size, 'flag': 'on', 'repeat': repeat, 'seconds': SECONDS,
                             **{key: result[key] for key in ('offered_mpps', 'rx_mpps', 'loss_pct')}, **egress(path), 'path': Path(path).name})
                ndr.save(args.output / 'trials.json', rows)
                with (args.output / 'trials.csv').open('w', newline='') as stream:
                    writer = csv.DictWriter(stream, list(rows[0]), lineterminator='\n')
                    writer.writeheader()
                    writer.writerows(rows)


if __name__ == '__main__':
    main()
