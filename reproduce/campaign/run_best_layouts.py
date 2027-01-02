#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Added work and real NFs with every system in its best core layout.

The sweeps of run_nf_cost.py, run_scan_depth.py and run_adapter_workload.py put
both ports' interrupts on the remote CPU 23 for every system. The two layout
searches (run_xpm_layout.py, run_adapter_layout.py) then found better layouts for
XPM and for both adapters. This run repeats five cells of the sweeps in them:

  1518 B, forwarding NFs, 0 and 200 ns of added work in the second native NF
  1518 B, payload_scan and nf_router, the scanner reads 64 or all 1472 bytes
    64 B, payload_scan and nf_router

Copying is the same build in XPM's layout. Every cell is overloaded for 10 s,
three times per system, in random order. Transfer and both adapters are then
confirmed for the scanner that reads 64 bytes. All loss is unintended loss.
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
from run_adapter_layout import in_layout
from run_adapter_workload import conditions as real_conditions
from run_local_irq import ADAPTERS, build_record, conditions as forwarding_conditions, interrupt_cpus, interrupts
from run_same_program import Repeating
from run_xpm_layout import OVERLOAD, core_plan, layout

sys.path.insert(0, str(HARNESS / 'bench/review'))
from adapter_plan import LAYOUTS

FULL = 1518 - 4 - 42
# label -> (frame size, real NFs, environment)
CELLS = {'w0': (1518, False, {'BENCH_NF_SPIN_NS': '0', 'BENCH_NF_SPIN_INDEX': '1'}),
         'w200': (1518, False, {'BENCH_NF_SPIN_NS': '200', 'BENCH_NF_SPIN_INDEX': '1'}),
         'd64': (1518, True, {'BENCH_E5_SCAN_BYTES': '64'}),
         f'd{FULL}': (1518, True, {'BENCH_E5_SCAN_BYTES': str(FULL)}),
         'overload': (64, True, {})}
CONFIRMED = 'd64'
# Offered rates include the quarter of the flows that the scanner filters.
SEEDS = {'transfer': 4_300_000, 'adapter-dedicated': 3_900_000, 'adapter-fused': 3_900_000}


def systems(forwarding, real, moved, chosen):
    """(system, real NFs) -> (variant, environment), each in the layout chosen for it before"""
    ours = layout(moved)
    found = {}
    for name, crossing in (('transfer', '0'), ('copy', '1')):
        for is_real, (variant, environment) in ((False, forwarding['xpm-remote']), (True, real['xpm-redirect'])):
            found[name, is_real] = variant, environment | ours | {'BENCH_CROSSING_COPY': crossing}
    for mode in ADAPTERS:
        theirs = interrupts(LAYOUTS[chosen[mode]][0]) | {'BENCH_ADAPTER_LAYOUT': chosen[mode]}
        for is_real, (variant, environment) in ((False, forwarding[f'{mode}-local']), (True, real[f'adapter-{mode}'])):
            found[f'adapter-{mode}', is_real] = variant, environment | theirs
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ('output', 'inputs', 'profile', 'baseline', 'implementation', 'manager', 'predictions', 'choice', 'adapter-choice'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--qualify-only', action='store_true')
    args = parser.parse_args()
    os.sched_setaffinity(0, {0})
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, ndr.stop)
    evidence = build_record.verify(args.baseline)
    chosen = {mode: entry['layout'] for mode, entry in json.loads(args.adapter_choice.read_text()).items()}
    found = systems(forwarding_conditions(args.implementation, args.baseline),
                    real_conditions(args.implementation, args.manager, args.baseline, 'nf_router'),
                    json.loads(args.choice.read_text())['moved_worker'], chosen)
    names = list(dict.fromkeys(name for name, _ in found))

    def cell(name, label):
        size, real, extra = CELLS[label]
        variant, environment = found[name, real]
        return variant, size, environment | extra

    with hardware_lock():
        run = Repeating(args.output, args.inputs, args.profile, {
            'experiment': 'best-layouts', 'kernel': platform.release(), 'pdr_loss_pct': .1, 'one_queue': True, 'overload_pps': OVERLOAD,
            'cells': CELLS, 'adapter_build': evidence, 'systems': {f'{name}-{"real" if real else "forwarding"}': value for (name, real), value in found.items()},
            'choice_sha256': ndr.digest(args.choice), 'adapter_choice_sha256': ndr.digest(args.adapter_choice),
            'predictions_sha256': ndr.digest(args.predictions)})
        run.freeze(args.predictions, args.manager, Path(evidence['nf']), Path(__file__).resolve(),
                   *(Path(entry['path']) for entry in evidence['upstream_nfs'].values()),
                   *(HARNESS / f'examples/upstream/{name}/build/{name}' for name in ('payload_scan', 'nf_router')))

        def check(name, label):
            """The threads and interrupts are in the layout, and the added work or crossing is applied."""
            directory = Path(run.rows[-1]['path'])
            variant, _, environment = cell(name, label)
            if interrupt_cpus(directory) != {int(environment['BENCH_DUT_DPDK_IRQ_CPU'])}:
                return False
            logs = [directory / 'raw/manager.log'] if name in ('transfer', 'copy') else sorted((directory / 'raw').glob('nf*.log'))
            if label == 'w200' and sum('"spin_ns":200,"spin_index":1' in log.read_text(errors='replace') for log in logs) != 1:
                return False
            if name in ('transfer', 'copy'):
                return all(line in logs[0].read_text(errors='replace') for line in core_plan(environment))
            mode = name.partition('-')[2]
            return in_layout(directory, mode, chosen[mode])

        for label in ('w200', 'd64'):
            for name in names:
                variant, size, environment = cell(name, label)
                result = run.point(variant, size, 100_000, 5, f'{name}-qualification-{label}', 1, environment)
                if not ndr.loss_pass(result, .1) or not check(name, label):
                    raise RuntimeError(f'{name} failed qualification in {label}')
        if args.qualify_only:
            return
        rng = random.Random('best-layouts')
        for repeat in range(1, 4):
            trials = [(name, label) for name in names for label in CELLS]
            rng.shuffle(trials)
            for name, label in trials:
                variant, size, environment = cell(name, label)
                try:
                    run.point(variant, size, OVERLOAD, 10, f'{name}-{label}', repeat, environment)
                except ndr.SourceCensored:
                    continue
                if not check(name, label):
                    raise RuntimeError(f'{name} left its layout in {label}')
        contest = {name: (cell(name, CONFIRMED)[0], cell(name, CONFIRMED)[2]) for name in SEEDS}
        confirm(run, CELLS[CONFIRMED][0], contest, SEEDS, rng, 'pdr')


if __name__ == '__main__':
    main()
