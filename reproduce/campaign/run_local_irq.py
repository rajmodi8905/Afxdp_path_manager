#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""The mixed chain with its shared interrupt core on the NIC's NUMA node.

In every other mixed-chain run both ports interrupt CPU 23, the one CPU of the
nine-CPU budget that is on another node than the NIC. The adapters leave CPU 29
idle, on the NIC's node, so their interrupts can move there. XPM uses all nine,
so its interrupts and control thread trade places with the second native NF.
Both ports keep one shared interrupt core, as before. This is the placement that
the single-kind ONVM chains already use (BENCH_DUT_IRQ_CPU=29).

Each system therefore appears in the old and in the local layout, in one
session, with the same generator and the redirect-only program.
Report the result whatever it is.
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
from run_egress_inline import REDIRECT, VARIANT
from run_same_program import Repeating

sys.path.insert(0, str(HARNESS / 'bench/baselines/onvm_native_adapter'))
import build_record

ADAPTERS = {'dedicated': 'onvm_native_adapter', 'fused': 'onvm_native_adapter_fused'}
START = {64: 3_800_000, 1518: 3_800_000}
OVERLOAD = {64: 6_000_000, 1518: 6_000_000}


def interrupts(cpu):
    return {'BENCH_DUT_DPDK_IRQ_CPU': str(cpu), 'BENCH_DUT_AF_XDP_IRQ_CPU': str(cpu)}


def conditions(implementation, baseline):
    """name -> (variant, environment)"""
    xpm = REDIRECT | {'BENCH_IMPLEMENTATION_ROOT': str(implementation), 'BENCH_REQUIRE_ZERO_COPY_AUDIT': '1', 'BENCH_CROSSING_COPY': '0'}
    adapter = {'BENCH_IMPLEMENTATION_ROOT': str(HARNESS), 'ONVM_AFXDP_BUILD_ROOT': str(baseline),
               'BENCH_ONVM_AFXDP_PMD': 'fixed', 'BENCH_REQUIRE_ZERO_COPY_AUDIT': '0'}
    systems = {'xpm-remote': (VARIANT, xpm | interrupts(23)),
               'xpm-local': (VARIANT, xpm | interrupts(27) | {'BENCH_MANAGER_CORE': '27', 'BENCH_NATIVE_NF_CORES': '26,23'})}
    for mode, variant in ADAPTERS.items():
        systems[f'{mode}-remote'] = (variant, adapter | interrupts(23))
        systems[f'{mode}-local'] = (variant, adapter | interrupts(29))
    return systems


def interrupt_cpus(directory):
    """Where the queue interrupts of this trial really went."""
    resources = json.loads((directory / 'raw/capacity-resource-plan.json').read_text())
    return {queue['cpu'] for interface in resources['irq_plan'].values() for queue in interface.values()}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ('output', 'inputs', 'profile', 'baseline', 'implementation', 'predictions'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--sizes', type=int, nargs='+', choices=START, default=[1518, 64])
    parser.add_argument('--qualify-only', action='store_true')
    args = parser.parse_args()
    os.sched_setaffinity(0, {0})
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, ndr.stop)
    evidence = build_record.verify(args.baseline)
    systems = conditions(args.implementation, args.baseline)
    with hardware_lock():
        run = Repeating(args.output, args.inputs, args.profile, {
            'experiment': 'local-irq', 'kernel': platform.release(), 'sizes': args.sizes, 'pdr_loss_pct': .1, 'one_queue': True,
            'overload_pps': OVERLOAD, 'adapter_build': evidence, 'systems': systems,
            'predictions_sha256': ndr.digest(args.predictions)})
        run.freeze(args.predictions, Path(evidence['nf']), Path(__file__).resolve())
        for name, (variant, environment) in systems.items():
            result = run.point(variant, 64, 100_000, 5, f'{name}-qualification', 1, environment)
            placed = interrupt_cpus(Path(run.rows[-1]['path']))
            if not ndr.loss_pass(result, .1) or placed != {int(environment['BENCH_DUT_DPDK_IRQ_CPU'])}:
                raise RuntimeError(f'{name} failed qualification, with interrupts on {placed}')
        if args.qualify_only:
            return
        for size in args.sizes:
            rng = random.Random(f'local-irq-{size}')
            order = list(systems)
            for repeat in range(1, 4):
                rng.shuffle(order)
                for name in order:
                    variant, environment = systems[name]
                    try:
                        run.point(variant, size, OVERLOAD[size], 10, f'{name}-overload', repeat, environment)
                    except ndr.SourceCensored:
                        continue             # the row keeps its state and evidence
            confirm(run, size, systems, dict.fromkeys(systems, START[size]), rng, 'pdr')


if __name__ == '__main__':
    main()
