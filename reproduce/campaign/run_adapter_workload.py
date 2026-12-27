#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Scan, encrypt and monitor chain on XPM and on both adapters, interleaved.

Every system runs the unmodified upstream payload_scan and aes_encrypt and two
native flow monitors on the same CPUs, with the redirect-only XDP program. The
dedicated adapter gives each monitor a process, and the fused adapter runs both
in one process. Loss is unintended loss: frames of the filtered flows are
expected to disappear (bench/p5/accounting.py).

Stock ONVM's aes_encrypt limits this chain, so similar rates are the likely
outcome. Report the result whatever it is.
"""
import argparse
import os
from pathlib import Path
import random
import signal
import sys

from interleaved import confirm, ndr
from paths import HARNESS, hardware_lock
from run_same_program import Repeating

sys.path.insert(0, str(HARNESS / 'bench/review'))
from adapter_plan import WORKLOAD_MODES, WORKLOAD_XPM_VARIANT, plan
sys.path.insert(0, str(HARNESS / 'bench/baselines/onvm_native_adapter'))
import build_record

COMMON_LOADS = {64: 400_000, 1518: 10_000}   # as in the December copy/transfer runs
SEEDS = {64: 805_819, 1518: 20_001}


def conditions(implementation, manager, baseline):
    """name -> (variant, environment); the same generator and queues for all."""
    xpm = {'BENCH_IMPLEMENTATION_ROOT': str(implementation), 'BENCH_MANAGER_BINARY': str(manager),
           'BENCH_XDP_PROG': 'xdp_redirect_prog', 'BENCH_CROSSING_COPY': '0',
           'BENCH_REQUIRE_ZERO_COPY_AUDIT': '1'}
    adapter = {'BENCH_IMPLEMENTATION_ROOT': str(HARNESS), 'ONVM_AFXDP_BUILD_ROOT': str(baseline),
               'BENCH_ONVM_AFXDP_PMD': 'fixed', 'BENCH_REQUIRE_ZERO_COPY_AUDIT': '0'}
    return {'xpm-redirect': (WORKLOAD_XPM_VARIANT, xpm),
            **{f'adapter-{mode}': (variant, adapter) for mode, variant in WORKLOAD_MODES.items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('output', 'inputs', 'profile', 'baseline', 'implementation', 'manager-64', 'manager-1518'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--sizes', type=int, nargs='+', choices=COMMON_LOADS, default=list(COMMON_LOADS))
    parser.add_argument('--session', type=int, default=1)
    parser.add_argument('--qualify-only', action='store_true')
    args = parser.parse_args()
    managers = {64: args.manager_64, 1518: args.manager_1518}
    os.sched_setaffinity(0, {0})
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, ndr.stop)
    evidence = build_record.verify(args.baseline)
    rng = random.Random(f'adapter-workload-{args.session}')
    sizes = list(args.sizes)
    rng.shuffle(sizes)
    systems = {size: conditions(args.implementation, managers[size], args.baseline) for size in sizes}
    with hardware_lock():
        run = Repeating(args.output, args.inputs, args.profile, {
            'experiment': 'adapter-scan-encrypt-monitor', 'session': args.session, 'sizes': sizes, 'one_queue': True,
            'pdr_loss_pct': .1, 'common_loads_pps': COMMON_LOADS, 'adapter_build': evidence,
            'placements': {mode: plan(mode, workload=True) for mode in WORKLOAD_MODES},
            'conditions': {str(size): entry for size, entry in systems.items()}})
        run.freeze(Path(__file__).resolve(), *{managers[size] for size in sizes}, Path(evidence['nf']),
                   *(Path(entry['path']) for entry in evidence['upstream_nfs'].values()),
                   args.implementation / 'examples/upstream/payload_scan/build/payload_scan',
                   args.implementation / 'examples/upstream/aes_encrypt/build/aes_encrypt')
        for size in sizes:
            for name, (variant, environment) in systems[size].items():
                result = run.point(variant, size, COMMON_LOADS[size], 5, f'{name}-qualification', 1, environment)
                if not ndr.loss_pass(result, .1):
                    raise RuntimeError(f'{name} failed low-load qualification at {size} B')
        if args.qualify_only:
            return
        for size in sizes:
            order = list(systems[size])
            for repeat in range(1, 6):
                rng.shuffle(order)
                for name in order:
                    variant, environment = systems[size][name]
                    run.point(variant, size, COMMON_LOADS[size], 30, f'{name}-common-load', repeat, environment)
            confirm(run, size, systems[size], dict.fromkeys(systems[size], SEEDS[size]), rng, 'pdr')


if __name__ == '__main__':
    main()
