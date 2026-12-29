#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Why copying stops under overload in XPM's best core layout. Exploratory.

In run_best_layouts.py, copying forwarded less than 0.01 Mpps in 12 of its 15
overloaded trials. Those trials differ from the earlier sweeps in the core layout
and in the offered rate. This run separates the two for 1518 B forwarding NFs:
copying in the shared layout at the two overloads, and in XPM's best layout at
five rates. Two 10 s trials each, in random order.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import random
import signal

from interleaved import ndr
from paths import hardware_lock
from run_best_layouts import CELLS
from run_local_irq import build_record, conditions, interrupt_cpus
from run_same_program import Repeating
from run_xpm_layout import core_plan, layout

SIZE, _, NO_WORK = CELLS['w0']
RATES = {'shared': (4_300_000, 6_000_000), 'best': (2_000_000, 2_400_000, 3_000_000, 4_300_000, 6_000_000)}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ('output', 'inputs', 'profile', 'baseline', 'implementation', 'choice'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    os.sched_setaffinity(0, {0})
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, ndr.stop)
    build_record.verify(args.baseline)
    variant, environment = conditions(args.implementation, args.baseline)['xpm-remote']
    environment = environment | NO_WORK | {'BENCH_CROSSING_COPY': '1'}
    layouts = {'shared': environment, 'best': environment | layout(json.loads(args.choice.read_text())['moved_worker'])}
    with hardware_lock():
        run = Repeating(args.output, args.inputs, args.profile, {
            'experiment': 'copy-layout', 'kernel': platform.release(), 'one_queue': True, 'exploratory': True,
            'rates': RATES, 'systems': layouts, 'variant': variant, 'choice_sha256': ndr.digest(args.choice)})
        run.freeze(Path(__file__).resolve())
        rng = random.Random('copy-layout')
        for repeat in (1, 2):
            trials = [(name, rate) for name, rates in RATES.items() for rate in rates]
            rng.shuffle(trials)
            for name, rate in trials:
                try:
                    run.point(variant, SIZE, rate, 10, f'copy-{name}', repeat, layouts[name])
                except ndr.SourceCensored:
                    continue
                directory = Path(run.rows[-1]['path'])
                if interrupt_cpus(directory) != {int(layouts[name]['BENCH_DUT_DPDK_IRQ_CPU'])}:
                    raise RuntimeError(f'interrupts left the {name} layout')
                log = (directory / 'raw/manager.log').read_text(errors='replace')
                if name == 'best' and not all(line in log for line in core_plan(layouts[name])):
                    raise RuntimeError('the threads left the best layout')


if __name__ == '__main__':
    main()
