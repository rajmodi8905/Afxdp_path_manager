#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Loss-limited capacity of the four ways to build one mixed chain, in one session.

XPM with ownership transfer, the same binaries with a copying crossing, and the
two zero-copy adapters, all with the redirect-only program. A cell is a frame
size and a number of nanoseconds of work added to the second native NF, for
example 1518:400. In each cell the search runs per system and the five 30 s
trials per candidate rate are interleaved. run_nf_cost.py varies the same work
at a fixed overload. Outcomes are registered in reproduce/inputs/capacity-predictions.json.
"""
import argparse
import os
from pathlib import Path
import platform
import random
import signal
import sys

from interleaved import confirm, ndr
from paths import HARNESS, hardware_lock
from run_egress_inline import REDIRECT
from run_followup import VARIANT
from run_same_program import Repeating

sys.path.insert(0, str(HARNESS / 'bench/baselines/onvm_native_adapter'))
import build_record

# First rates of the searches, from the saturated rates of the same day.
START = {'transfer': 4_000_000, 'copy': 2_000_000, 'adapter-dedicated': 3_800_000, 'adapter-fused': 3_800_000}


def cell(text):
    size, _, work = text.partition(':')
    if not 64 <= int(size) <= 1518 or not 0 <= int(work or 0) <= 100_000:
        raise argparse.ArgumentTypeError(f'Not a cell: {text}')
    return int(size), int(work or 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('output', 'inputs', 'profile', 'baseline', 'implementation', 'predictions'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--cells', type=cell, nargs='+', required=True)
    parser.add_argument('--qualify-only', action='store_true')
    args = parser.parse_args()
    os.sched_setaffinity(0, {0})
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, ndr.stop)
    evidence = build_record.verify(args.baseline)
    xpm = REDIRECT | {'BENCH_IMPLEMENTATION_ROOT': str(args.implementation), 'BENCH_REQUIRE_ZERO_COPY_AUDIT': '1'}
    adapter = {'BENCH_IMPLEMENTATION_ROOT': str(HARNESS), 'ONVM_AFXDP_BUILD_ROOT': str(args.baseline),
               'BENCH_ONVM_AFXDP_PMD': 'fixed', 'BENCH_REQUIRE_ZERO_COPY_AUDIT': '0'}
    systems = {'transfer': (VARIANT, xpm | {'BENCH_CROSSING_COPY': '0'}),
               'copy': (VARIANT, xpm | {'BENCH_CROSSING_COPY': '1'}),
               'adapter-dedicated': ('onvm_native_adapter', adapter),
               'adapter-fused': ('onvm_native_adapter_fused', adapter)}
    with hardware_lock():
        run = Repeating(args.output, args.inputs, args.profile, {
            'experiment': args.output.name, 'kernel': platform.release(), 'cells': args.cells, 'pdr_loss_pct': .1,
            'adapter_build': evidence, 'systems': systems, 'predictions_sha256': ndr.digest(args.predictions)})
        run.freeze(args.predictions, Path(evidence['nf']), Path(__file__).resolve())

        def applied(name, work):
            """The process that hosts the second native NF reported this setting."""
            raw = Path(run.rows[-1]['path']) / 'raw'
            logs = [raw / 'manager.log'] if name in ('transfer', 'copy') else sorted(raw.glob('nf*.log'))
            return sum(f'"spin_ns":{work},"spin_index":1' in log.read_text(errors='replace') for log in logs) == 1

        def with_work(work):
            added = {'BENCH_NF_SPIN_NS': str(work), 'BENCH_NF_SPIN_INDEX': '1'} if work else {}
            return {name: (variant, environment | added) for name, (variant, environment) in systems.items()}

        for size, work in sorted({args.cells[0], args.cells[-1]}):
            for name, (variant, environment) in with_work(work).items():
                result = run.point(variant, size, 100_000, 5, f'{name}-qualification', 1, environment)
                if not ndr.loss_pass(result, .1) or work and not applied(name, work):
                    raise RuntimeError(f'{name} failed qualification at {size} B with {work} ns of added work')
        if args.qualify_only:
            return
        for size, work in args.cells:
            rng = random.Random(f'capacity-{size}-{work}')
            # An NF of W ns cannot pass more than 1/W, so the search starts below that.
            seeds = {name: int(min(rate, .9e9 / (work + 30))) for name, rate in START.items()}
            confirm(run, size, with_work(work), seeds, rng, f'pdr-w{work}')


if __name__ == '__main__':
    main()
