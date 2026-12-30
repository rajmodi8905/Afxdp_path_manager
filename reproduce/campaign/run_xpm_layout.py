#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Which XPM worker should make room for the interrupts, and does it catch up with the adapters?

run_local_irq.py puts the shared interrupt core on the NIC's NUMA node. The
adapters have an idle CPU there. In the O2A direction every XPM worker handles
packets, so one of its eight workers must move to CPU 23 on the other node.
That run moved the second native NF, without a reason to prefer it.

Part 1 moves each worker in turn, with three 10 s trials at 6 Mpps per frame
size, in random order. The rule, fixed before the first trial: take the layout
with the highest geometric mean of its median delivered rates at 64 and 1518 B.
Part 2 compares that layout with both adapters in new loss-limited searches.
Part 1 is only for the choice and is never quoted as a lead over the adapters.

--choice continues part 2 with the layout that an earlier part 1 chose. A later
--session repeats it in another random order.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import random
import signal
from statistics import geometric_mean, median

from interleaved import confirm, ndr
from paths import hardware_lock
from run_local_irq import build_record, conditions, interrupt_cpus, interrupts
from run_same_program import Repeating

HOME = {'port0-rx': 24, 'port0-tx': 25, 'native-1': 26, 'native-2': 27, 'port1-rx': 28, 'port1-tx': 29, 'onvm-1': 30, 'onvm-2': 31}
REMOTE = 23
OVERLOAD, START = 6_000_000, 3_800_000
SELECTION_SIZES = (64, 1518)


def layout(moved):
    """The worker `moved` goes to the remote CPU. Interrupts and the control thread take its CPU."""
    cpu = HOME | {moved: REMOTE}
    free = HOME[moved]
    return interrupts(free) | {
        'BENCH_MANAGER_CORE': str(free), 'BENCH_NATIVE_NF_CORES': f"{cpu['native-1']},{cpu['native-2']}",
        'BENCH_ONVM_NF_CORES': f"{cpu['onvm-1']},{cpu['onvm-2']}", 'BENCH_PORT0_RX_CORE': str(cpu['port0-rx']),
        'BENCH_PORT0_TX_CORE': str(cpu['port0-tx']), 'BENCH_PORT1_RX_CORE': str(cpu['port1-rx']), 'BENCH_PORT1_TX_CORE': str(cpu['port1-tx'])}


def core_plan(environment):
    """The lines that the manager logs for this layout."""
    env = environment
    native, onvm = env['BENCH_NATIVE_NF_CORES'].split(','), env['BENCH_ONVM_NF_CORES'].split(',')
    return [f"Core plan: p0-rx={env['BENCH_PORT0_RX_CORE']} p0-tx={env['BENCH_PORT0_TX_CORE']} manager={env['BENCH_MANAGER_CORE']} "
            f"p1-rx={env['BENCH_PORT1_RX_CORE']} p1-tx={env['BENCH_PORT1_TX_CORE']}",
            *(f'Core plan: native NF {i}={cpu}' for i, cpu in enumerate(native)),
            *(f'Core plan: ONVM NF {i}={cpu}' for i, cpu in enumerate(onvm, 1))]


def choose(rows, layouts=HOME):
    """The registered rule. rows: (layout, frame size, delivered Mpps)."""
    scores = {}
    for moved in layouts:
        medians = [median(rate for name, size, rate in rows if (name, size) == (moved, wanted)) for wanted in SELECTION_SIZES
                   if any((name, size) == (moved, wanted) for name, size, _ in rows)]
        if len(medians) == len(SELECTION_SIZES):
            scores[moved] = geometric_mean(medians)
    return max(scores, key=scores.get), scores


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ('output', 'inputs', 'profile', 'baseline', 'implementation', 'predictions'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--sizes', type=int, nargs='+', default=[1518, 64, 1024, 512])
    parser.add_argument('--choice', type=Path, help='choice.json of a finished part 1, to run only part 2')
    parser.add_argument('--session', type=int, default=1)
    parser.add_argument('--qualify-only', action='store_true')
    args = parser.parse_args()
    os.sched_setaffinity(0, {0})
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, ndr.stop)
    evidence = build_record.verify(args.baseline)
    systems = conditions(args.implementation, args.baseline)
    variant, remote = systems['xpm-remote']
    chosen = json.loads(args.choice.read_text())['moved_worker'] if args.choice else None
    layouts = {moved: (variant, remote | layout(moved)) for moved in ([chosen] if chosen else HOME)}
    adapters = {name: systems[name] for name in ('dedicated-local', 'fused-local')}
    with hardware_lock():
        run = Repeating(args.output, args.inputs, args.profile, {
            'experiment': 'xpm-layout', 'session': args.session, 'kernel': platform.release(), 'sizes': args.sizes, 'pdr_loss_pct': .1, 'one_queue': True,
            'overload_pps': OVERLOAD, 'adapter_build': evidence, 'systems': layouts | adapters,
            'choice_sha256': ndr.digest(args.choice) if args.choice else None,
            'predictions_sha256': ndr.digest(args.predictions)})
        run.freeze(args.predictions, Path(evidence['nf']), Path(__file__).resolve())
        for name, (variant, environment) in (layouts | adapters).items():
            label = f'moved-{name}' if name in layouts else name
            result = run.point(variant, 64, 100_000, 5, f'{label}-qualification', 1, environment)
            directory = Path(run.rows[-1]['path'])
            placed = interrupt_cpus(directory)
            if not ndr.loss_pass(result, .1) or placed != {int(environment['BENCH_DUT_DPDK_IRQ_CPU'])}:
                raise RuntimeError(f'{label} failed qualification, with interrupts on {placed}')
            if name in layouts:
                log = (directory / 'raw/manager.log').read_text(errors='replace')
                missing = [line for line in core_plan(environment) if line not in log]
                if missing:
                    raise RuntimeError(f'{label} did not start in its layout: {missing}')
        if args.qualify_only:
            return
        seed = 'xpm-layout-' + '-'.join(map(str, args.sizes)) if chosen else 'xpm-layout'
        rng = random.Random(seed + (f'-session-{args.session}' if args.session > 1 else ''))
        rows = []
        for repeat in range(1, 1 if chosen else 4):
            trials = [(moved, size) for moved in layouts for size in SELECTION_SIZES]
            rng.shuffle(trials)
            for moved, size in trials:
                variant, environment = layouts[moved]
                try:
                    result = run.point(variant, size, OVERLOAD, 10, f'moved-{moved}-overload', repeat, environment)
                except ndr.SourceCensored:
                    continue
                rows.append((moved, size, result['rx_mpps']))
        best = chosen
        if not chosen:
            best, scores = choose(rows)
            ndr.save(args.output / 'choice.json', {'moved_worker': best, 'geometric_mean_mpps': scores, 'trials': rows})
        contest = {'xpm-best': layouts[best]} | adapters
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
