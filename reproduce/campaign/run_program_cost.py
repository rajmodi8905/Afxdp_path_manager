#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Saturated rate of the mixed chain with each XDP program, and of both adapters.

The classifier's rate changed between kernel builds while the redirect-only
program and the adapters barely moved. This short interleaved run measures all
four on the running kernel with the unchanged manager and XDP object. The
registered outcomes are in reproduce/inputs/program-cost-predictions.json.
"""
import argparse
import os
from pathlib import Path
import platform
import random
import signal
import sys

from interleaved import ndr
from paths import HARNESS, hardware_lock
from run_egress_inline import REDIRECT
from run_followup import VARIANT
from run_same_program import Repeating

sys.path.insert(0, str(HARNESS / 'bench/baselines/onvm_native_adapter'))
import build_record

OFFERED_PPS = 4_600_000


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('output', 'inputs', 'profile', 'baseline', 'implementation', 'predictions'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--sizes', type=int, nargs='+', default=[64, 1024, 1518])
    parser.add_argument('--repetitions', type=int, default=3)
    parser.add_argument('--qualify-only', action='store_true')
    args = parser.parse_args()
    os.sched_setaffinity(0, {0})
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, ndr.stop)
    evidence = build_record.verify(args.baseline)
    xpm = REDIRECT | {'BENCH_IMPLEMENTATION_ROOT': str(args.implementation), 'BENCH_REQUIRE_ZERO_COPY_AUDIT': '1'}
    adapter = {'BENCH_IMPLEMENTATION_ROOT': str(HARNESS), 'ONVM_AFXDP_BUILD_ROOT': str(args.baseline),
               'BENCH_ONVM_AFXDP_PMD': 'fixed', 'BENCH_REQUIRE_ZERO_COPY_AUDIT': '0'}
    systems = {'xpm-redirect': (VARIANT, xpm),
               'xpm-classifier': (VARIANT, xpm | {'BENCH_XDP_PROG': 'xdp_sock_prog'}),
               'adapter-dedicated': ('onvm_native_adapter', adapter),
               'adapter-fused': ('onvm_native_adapter_fused', adapter)}
    with hardware_lock():
        run = Repeating(args.output, args.inputs, args.profile, {
            'experiment': 'program-cost', 'kernel': platform.release(), 'offered_pps': OFFERED_PPS, 'seconds': 10,
            'sizes': args.sizes, 'repetitions': args.repetitions, 'systems': systems, 'adapter_build': evidence,
            'predictions_sha256': ndr.digest(args.predictions)})
        run.freeze(args.predictions, Path(evidence['nf']), Path(__file__).resolve())
        rows, rng = [], random.Random('program-cost')
        for name, (variant, environment) in systems.items():
            result = run.point(variant, 64, 100_000, 5, f'{name}-qualification', 1, environment)
            if not ndr.loss_pass(result, .1):
                raise RuntimeError(f'{name} failed qualification')
            if name.startswith('xpm-'):
                log = (Path(run.rows[-1]['path']) / 'raw/manager.log').read_text(errors='replace')
                if f"XDP Prog:    {environment['BENCH_XDP_PROG']}" not in log:
                    raise RuntimeError(f'{name} did not select its XDP program')
        if args.qualify_only:
            return
        for repeat in range(1, args.repetitions + 1):
            trials = [(name, size) for name in systems for size in args.sizes]
            rng.shuffle(trials)
            for name, size in trials:
                variant, environment = systems[name]
                try:
                    result = run.point(variant, size, OFFERED_PPS, 10, f'{name}-saturated', repeat, environment)
                except ndr.SourceCensored:
                    continue
                rows.append({'system': name, 'frame_bytes': size, 'repeat': repeat, 'path': run.rows[-1]['path'],
                             **{key: result[key] for key in ('offered_mpps', 'rx_mpps', 'loss_pct')}})
                ndr.save(args.output / 'trials.json', rows)


if __name__ == '__main__':
    main()
