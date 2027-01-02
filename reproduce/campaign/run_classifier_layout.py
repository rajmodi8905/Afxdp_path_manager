#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""The inspecting XDP program in XPM's best core layout, against both adapters in theirs.

The redirect-only program takes every packet of its queue. The classifier inspects each
packet and can pass traffic to the kernel, which is the case that motivates AF_XDP. All
searched layouts were measured with the redirect program only. This run adds the
classifier, in one session with the redirect program and both adapters, whose driver
always attaches a redirect-only program. Layouts, search, and sizes are those of
run_xpm_layout.py. Report the result whatever it is.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import random
import signal

from interleaved import confirm, ndr
from paths import hardware_lock
from run_local_irq import build_record, conditions, interrupt_cpus
from run_same_program import Repeating
from run_xpm_layout import OVERLOAD, START, core_plan, layout

CLASSIFIER = 'xdp_sock_prog'


def contest(implementation, baseline, moved):
    """name -> (variant, environment)"""
    systems = conditions(implementation, baseline)
    variant, remote = systems['xpm-remote']
    redirect = remote | layout(moved)
    return {'xpm-redirect': (variant, redirect), 'xpm-classifier': (variant, redirect | {'BENCH_XDP_PROG': CLASSIFIER}),
            'dedicated-local': systems['dedicated-local'], 'fused-local': systems['fused-local']}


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
    systems = contest(args.implementation, args.baseline, json.loads(args.choice.read_text())['moved_worker'])
    with hardware_lock():
        run = Repeating(args.output, args.inputs, args.profile, {
            'experiment': 'classifier-layout', 'kernel': platform.release(), 'sizes': args.sizes, 'pdr_loss_pct': .1, 'one_queue': True,
            'overload_pps': OVERLOAD, 'adapter_build': evidence, 'systems': systems, 'choice_sha256': ndr.digest(args.choice),
            'predictions_sha256': ndr.digest(args.predictions)})
        run.freeze(args.predictions, Path(evidence['nf']), Path(__file__).resolve())
        for name, (variant, environment) in systems.items():
            result = run.point(variant, 64, 100_000, 5, f'{name}-qualification', 1, environment)
            directory = Path(run.rows[-1]['path'])
            placed = interrupt_cpus(directory)
            if not ndr.loss_pass(result, .1) or placed != {int(environment['BENCH_DUT_DPDK_IRQ_CPU'])}:
                raise RuntimeError(f'{name} failed qualification, with interrupts on {placed}')
            if name.startswith('xpm-'):
                log = (directory / 'raw/manager.log').read_text(errors='replace')
                missing = [line for line in [*core_plan(environment), f"XDP Prog:    {environment['BENCH_XDP_PROG']}"] if line not in log]
                if missing:
                    raise RuntimeError(f'{name} did not start as planned: {missing}')
        if args.qualify_only:
            return
        rng, order = random.Random('classifier-layout'), list(systems)
        for size in args.sizes:
            for repeat in range(1, 4):
                rng.shuffle(order)
                for name in order:
                    variant, environment = systems[name]
                    try:
                        run.point(variant, size, OVERLOAD, 10, f'{name}-overload', repeat, environment)
                    except ndr.SourceCensored:
                        continue
            confirm(run, size, systems, dict.fromkeys(systems, START), rng, 'pdr')


if __name__ == '__main__':
    main()
