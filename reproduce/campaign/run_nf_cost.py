#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""How expensive may an NF be before avoiding the crossing copy stops mattering?

The second native NF busy-waits W ns per packet. Transfer, same-build copying and
both adapters are saturated at every W, interleaved, with the redirect-only
program. Transfer and copying are then confirmed at W = 0 with that program. See
reproduce/inputs/nf-cost-predictions.json for the registered outcomes.
"""
import argparse
import os
from pathlib import Path
import random
import signal
from statistics import median
import sys

from interleaved import confirm, ndr
from paths import HARNESS, hardware_lock
from run_egress_inline import REDIRECT
from run_followup import VARIANT
from run_same_program import Repeating

sys.path.insert(0, str(HARNESS / 'bench/baselines/onvm_native_adapter'))
import build_record

ADDED_NS = (0, 100, 200, 300, 400, 500, 600, 800, 1200)
OFFERED_PPS = 4_300_000


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('output', 'inputs', 'profile', 'baseline', 'implementation', 'predictions'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--size', type=int, default=1518)
    parser.add_argument('--added-ns', type=int, nargs='+', default=list(ADDED_NS))
    parser.add_argument('--repetitions', type=int, default=3)
    parser.add_argument('--skip-confirmation', action='store_true')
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
    rng = random.Random(f'nf-cost-{args.size}')
    with hardware_lock():
        run = Repeating(args.output, args.inputs, args.profile, {
            'experiment': 'nf-cost', 'frame_bytes': args.size, 'added_ns': args.added_ns, 'offered_pps': OFFERED_PPS,
            'seconds': 10, 'repetitions': args.repetitions, 'adapter_build': evidence, 'systems': systems,
            'predictions_sha256': ndr.digest(args.predictions)})
        run.freeze(args.predictions, Path(evidence['nf']), Path(__file__).resolve())
        rows = []

        def spin(work):
            return {'BENCH_NF_SPIN_NS': str(work), 'BENCH_NF_SPIN_INDEX': '1'}

        def applied(name, work):
            """The process that hosts the second native NF reported this setting."""
            raw = Path(run.rows[-1]['path']) / 'raw'
            logs = [raw / 'manager.log'] if name in ('transfer', 'copy') else sorted(raw.glob('nf*.log'))
            found = sum(f'"spin_ns":{work},"spin_index":1' in log.read_text(errors='replace') for log in logs)
            return found == (1 if work or name in ('transfer', 'copy') else 0)

        for name, (variant, environment) in systems.items():
            for work in (0, 1200):
                result = run.point(variant, args.size, 100_000, 5, f'{name}-qualification-w{work}', 1,
                                   environment | spin(work))
                if not ndr.loss_pass(result, .1) or not applied(name, work):
                    raise RuntimeError(f'{name} failed qualification with {work} ns of added work')
        if args.qualify_only:
            return
        for repeat in range(1, args.repetitions + 1):
            trials = [(name, work) for name in systems for work in args.added_ns]
            rng.shuffle(trials)
            for name, work in trials:
                variant, environment = systems[name]
                try:
                    result = run.point(variant, args.size, OFFERED_PPS, 10, f'{name}-w{work}', repeat,
                                       environment | spin(work))
                except ndr.SourceCensored:
                    continue
                if not applied(name, work):
                    raise RuntimeError(f'{name} did not apply {work} ns of added work')
                rows.append({'system': name, 'added_ns': work, 'repeat': repeat, 'frame_bytes': args.size,
                             'offered_mpps': result['offered_mpps'], 'rx_mpps': result['rx_mpps'],
                             'loss_pct': result['loss_pct'], 'path': run.rows[-1]['path']})
                ndr.save(args.output / 'trials.json', rows)
        if not args.skip_confirmation:
            modes = {name: systems[name] for name in ('transfer', 'copy')}
            seeds = {name: int(1e6 * median(row['rx_mpps'] for row in rows
                                            if row['system'] == name and row['added_ns'] == 0)) for name in modes}
            confirm(run, args.size, modes, seeds, rng, 'pdr')


if __name__ == '__main__':
    main()
