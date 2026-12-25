#!/usr/bin/env python3
"""Single-queue forwarding references with the sequenced capacity generator."""
import argparse
import math
import os
from pathlib import Path
import random
from statistics import median

from run_followup import Series, ndr
from paths import hardware_lock


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--variant', choices=('testpmd_io', 'xdpsock_l2fwd', 'modern_afxdp_io'), required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--inputs', type=Path, required=True)
    parser.add_argument('--profile', type=Path, required=True)
    parser.add_argument('--binary', type=Path, required=True)
    parser.add_argument('--session', type=int, required=True)
    args = parser.parse_args()
    os.sched_setaffinity(0, {0})
    binary_env = {'testpmd_io': 'BENCH_TESTPMD_BINARY', 'xdpsock_l2fwd': 'BENCH_XDPSOCK_BINARY',
                  'modern_afxdp_io': 'BENCH_MODERN_TESTPMD_BINARY'}[args.variant]
    overrides = {binary_env: str(args.binary.resolve()), 'BENCH_DUT_IRQ_CPU': '23'}
    sizes = [64, 128, 1024, 1518]
    random.Random(20261225 + args.session).shuffle(sizes)
    with hardware_lock():
        series = Series(args.output, args.inputs, args.profile,
                        {'experiment': args.variant, 'session': args.session, 'frame_sizes': sizes,
                         'one_queue': True, 'pdr_loss_pct': .1, 'repetitions': 5, 'duration_seconds': 30})
        series.freeze(args.binary.resolve())
        for size in (64, 1518):
            result = series.point(args.variant, size, 100000, 5, 'qualification', 1, overrides)
            if not ndr.loss_pass(result, 0):
                raise RuntimeError(f'{args.variant} failed zero-loss qualification at {size} B')
        for size in sizes:
            def survey(rate):
                return ndr.survey_majority(lambda rep: series.point(args.variant, size, rate, 5, 'survey', rep, overrides), .1)
            bounds = ndr.search(survey, 8_000_000, math.floor(1e11 / ((size + 20) * 8)), .1)
            if bounds['passing_pps'] is None:
                raise RuntimeError(f'No passing survey for {args.variant}, {size} B')
            rate = max(1000, int(.98 * bounds['passing_pps']))
            attempts, repeated = [], set()
            for iteration in range(32):
                group = []
                for rep in range(1, 6):
                    for retry in range(3):
                        try:
                            group.append(series.point(args.variant, size, rate, 30,
                                         f'confirm{iteration}-try{retry}', rep, overrides))
                            break
                        except ndr.SourceCensored:
                            continue
                passing = sum(ndr.loss_pass(row, .1) for row in group)
                attempts.append({'rate_pps': rate, 'valid_trials': len(group), 'passing_trials': passing, 'records': group})
                if passing == 5:
                    ndr.save(args.output / f'pdr-{size}.json', {'survey': bounds, 'attempts': attempts,
                             'offered_mpps': median(row['offered_mpps'] for row in group),
                             'delivered_mpps': median(row['rx_mpps'] for row in group)})
                    break
                if len(group) == 5 and passing >= 3 and rate not in repeated:
                    repeated.add(rate)
                else:
                    rate = max(1000, int(rate * (.95 if len(group) == 5 else .8)))
            else:
                raise RuntimeError(f'No five-run confirmation for {args.variant}, {size} B')


if __name__ == '__main__':
    main()
