#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Chains of real NFs on XPM and on both adapters, interleaved.

Every system runs two unmodified upstream ONVM NFs and two native flow monitors
on the same CPUs, with the redirect-only XDP program. The first NF is
payload_scan. The second is aes_encrypt, which limits its chain, or nf_router,
which is cheap. XPM also runs the router chain with the copying crossing of the
same build. The dedicated adapter gives each monitor a process, and the fused
adapter runs both in one process. Loss is unintended loss: frames of the
filtered flows are expected to disappear (bench/p5/accounting.py).

Report the result whatever it is.
"""
import argparse
import os
from pathlib import Path
import random
import signal
import sys

from interleaved import confirm, ndr
from paths import HARNESS, hardware_lock
from run_egress_inline import REDIRECT
from run_same_program import Repeating

sys.path.insert(0, str(HARNESS / 'bench/review'))
from adapter_plan import WORKLOAD_MODES, WORKLOAD_XPM_VARIANT, plan
sys.path.insert(0, str(HARNESS / 'bench/baselines/onvm_native_adapter'))
import build_record

SECOND = {
    # The common loads and seeds of the December copy/transfer runs.
    'aes_encrypt': {'loads': {64: 400_000, 1518: 10_000}, 'seeds': {64: 805_819, 1518: 20_001}},
    'nf_router': {'loads': {64: 1_000_000, 1518: 1_000_000}, 'seeds': {64: 3_000_000, 1518: 2_000_000}},
}


def conditions(implementation, manager, baseline, second):
    """name -> (variant, environment); the same generator and queues for all."""
    xpm = REDIRECT | {
           'BENCH_IMPLEMENTATION_ROOT': str(implementation), 'BENCH_MANAGER_BINARY': str(manager), 'BENCH_CROSSING_COPY': '0',
           'BENCH_REQUIRE_ZERO_COPY_AUDIT': '1', 'BENCH_E5_SECOND_NF': second}
    adapter = {'BENCH_IMPLEMENTATION_ROOT': str(HARNESS), 'ONVM_AFXDP_BUILD_ROOT': str(baseline),
               'BENCH_ONVM_AFXDP_PMD': 'fixed', 'BENCH_REQUIRE_ZERO_COPY_AUDIT': '0', 'BENCH_E5_SECOND_NF': second}
    copying = {'xpm-copy': (WORKLOAD_XPM_VARIANT, xpm | {'BENCH_CROSSING_COPY': '1'})} if second == 'nf_router' else {}
    return {'xpm-redirect': (WORKLOAD_XPM_VARIANT, xpm), **copying,
            **{f'adapter-{mode}': (variant, adapter) for mode, variant in WORKLOAD_MODES.items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('output', 'inputs', 'profile', 'baseline', 'implementation', 'manager'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--second', choices=SECOND, required=True)
    parser.add_argument('--sizes', type=int, nargs='+', choices=(64, 1518), default=[64, 1518])
    parser.add_argument('--session', type=int, default=1)
    parser.add_argument('--qualify-only', action='store_true')
    args = parser.parse_args()
    loads, seeds = SECOND[args.second]['loads'], SECOND[args.second]['seeds']
    os.sched_setaffinity(0, {0})
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, ndr.stop)
    evidence = build_record.verify(args.baseline)
    rng = random.Random(f'adapter-workload-{args.second}-{args.session}')
    sizes = list(args.sizes)
    rng.shuffle(sizes)
    systems = conditions(args.implementation, args.manager, args.baseline, args.second)
    with hardware_lock():
        run = Repeating(args.output, args.inputs, args.profile, {
            'experiment': 'real-nf-chain', 'second_nf': args.second, 'session': args.session, 'sizes': sizes, 'one_queue': True,
            'pdr_loss_pct': .1, 'common_loads_pps': loads, 'adapter_build': evidence,
            'placements': {mode: plan(mode, workload=True, second=args.second) for mode in WORKLOAD_MODES},
            'conditions': systems})
        run.freeze(Path(__file__).resolve(), args.manager, Path(evidence['nf']),
                   *(Path(entry['path']) for entry in evidence['upstream_nfs'].values()),
                   *(HARNESS / f'examples/upstream/{name}/build/{name}' for name in ('payload_scan', args.second)))
        for size in sizes:
            for name, (variant, environment) in systems.items():
                result = run.point(variant, size, loads[size], 5, f'{name}-qualification', 1, environment)
                if not ndr.loss_pass(result, .1):
                    raise RuntimeError(f'{name} failed low-load qualification at {size} B')
        if args.qualify_only:
            return
        for size in sizes:
            order = list(systems)
            for repeat in range(1, 6):
                rng.shuffle(order)
                for name in order:
                    variant, environment = systems[name]
                    run.point(variant, size, loads[size], 30, f'{name}-common-load', repeat, environment)
            confirm(run, size, systems, dict.fromkeys(systems, seeds[size]), rng, 'pdr')


if __name__ == '__main__':
    main()
