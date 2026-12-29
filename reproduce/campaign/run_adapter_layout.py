#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Do the adapters gain as much as XPM from a search over core layouts?

run_xpm_layout.py tried eight layouts for XPM and gave each adapter one. This run
gives each adapter five layouts with its shared interrupt core on the NIC's NUMA
node (adapter_plan.LAYOUTS): the interrupts next to the RX thread, the TX thread,
a native function, or an ONVM NF on the L3 cache that two CPUs share, and the RX
next to the TX thread.

Part 1 offers 6 Mpps for 10 s, three times per layout and frame size, in random
order. The rule is that of run_xpm_layout.py: for each adapter, take the layout with
the highest geometric mean of its median delivered rates at 64 and 1518 B.
Part 2 compares both adapters in these layouts with the chosen XPM layout in new
loss-limited searches. Part 1 is only for the choice.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import random
import signal
import sys

from interleaved import confirm, ndr
from paths import HARNESS, hardware_lock
from run_local_irq import ADAPTERS, build_record, conditions, interrupt_cpus, interrupts
from run_same_program import Repeating
from run_xpm_layout import OVERLOAD, SELECTION_SIZES, START, choose, core_plan, layout

sys.path.insert(0, str(HARNESS / 'bench/review'))
from adapter_plan import LAYOUTS


def candidates(systems):
    """name -> (variant, environment) for each adapter in each layout"""
    return {f'{mode}-{name}': (systems[f'{mode}-local'][0], systems[f'{mode}-local'][1] | interrupts(cpu) | {'BENCH_ADAPTER_LAYOUT': name})
            for mode in ADAPTERS for name, (cpu, _) in LAYOUTS.items()}


def in_layout(directory, mode, name):
    """The threads that the ONVM manager reports are where the layout puts them."""
    placement = json.loads((directory / 'raw/adapter-build.json').read_text())['placement']
    roles, (cpu, moved) = placement['roles'], LAYOUTS[name]
    log = (directory / 'raw/manager.log').read_text(errors='replace')
    return (placement['mode'] == mode and roles['irq'] == cpu
            and all(roles[role] == moved.get(home, home) for role, home in (('manager', 24), ('tx', 25), ('rx', 28), ('onvm-1', 30)))
            and all(f'Core {roles[role]}: Running {text} thread' in log for role, text in (('manager', 'master'), ('tx', 'TX'), ('rx', 'RX'))))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ('output', 'inputs', 'profile', 'baseline', 'implementation', 'predictions', 'choice'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--sizes', type=int, nargs='+', default=[1518, 64])
    parser.add_argument('--qualify-only', action='store_true')
    args = parser.parse_args()
    os.sched_setaffinity(0, {0})
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, ndr.stop)
    evidence = build_record.verify(args.baseline)
    systems = conditions(args.implementation, args.baseline)
    variant, remote = systems['xpm-remote']
    xpm = variant, remote | layout(json.loads(args.choice.read_text())['moved_worker'])
    adapters = candidates(systems)
    with hardware_lock():
        run = Repeating(args.output, args.inputs, args.profile, {
            'experiment': 'adapter-layout', 'kernel': platform.release(), 'sizes': args.sizes, 'pdr_loss_pct': .1, 'one_queue': True,
            'overload_pps': OVERLOAD, 'adapter_build': evidence, 'systems': adapters | {'xpm-best': xpm},
            'choice_sha256': ndr.digest(args.choice), 'predictions_sha256': ndr.digest(args.predictions)})
        run.freeze(args.predictions, Path(evidence['nf']), Path(__file__).resolve())
        for name, (variant, environment) in (adapters | {'xpm-best': xpm}).items():
            result = run.point(variant, 64, 100_000, 5, f'{name}-qualification', 1, environment)
            directory = Path(run.rows[-1]['path'])
            placed = interrupt_cpus(directory)
            if not ndr.loss_pass(result, .1) or placed != {int(environment['BENCH_DUT_DPDK_IRQ_CPU'])}:
                raise RuntimeError(f'{name} failed qualification, with interrupts on {placed}')
            if name == 'xpm-best':
                log = (directory / 'raw/manager.log').read_text(errors='replace')
                right = all(line in log for line in core_plan(environment))
            else:
                right = in_layout(directory, *name.split('-', 1))
            if not right:
                raise RuntimeError(f'{name} did not start in its layout')
        if args.qualify_only:
            return
        rng = random.Random('adapter-layout')
        rows = {mode: [] for mode in ADAPTERS}
        for repeat in range(1, 4):
            trials = [(mode, name, size) for mode in ADAPTERS for name in LAYOUTS for size in SELECTION_SIZES]
            rng.shuffle(trials)
            for mode, name, size in trials:
                variant, environment = adapters[f'{mode}-{name}']
                try:
                    result = run.point(variant, size, OVERLOAD, 10, f'{mode}-{name}-overload', repeat, environment)
                except ndr.SourceCensored:
                    continue
                rows[mode].append((name, size, result['rx_mpps']))
        contest, record = {'xpm-best': xpm}, {}
        for mode in ADAPTERS:
            best, scores = choose(rows[mode], LAYOUTS)
            record[mode] = {'layout': best, 'geometric_mean_mpps': scores, 'trials': rows[mode]}
            contest[f'{mode}-best'] = adapters[f'{mode}-{best}']
        ndr.save(args.output / 'choice.json', record)
        for size in args.sizes:
            order = list(contest)
            for repeat in range(1, 4):
                rng.shuffle(order)
                for name in order:
                    variant, environment = contest[name]
                    try:
                        run.point(variant, size, OVERLOAD, 10, f'{name}-overload', repeat, environment)
                    except ndr.SourceCensored:
                        continue
            confirm(run, size, contest, dict.fromkeys(contest, START), rng, 'pdr')


if __name__ == '__main__':
    main()
