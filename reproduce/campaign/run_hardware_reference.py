#!/usr/bin/env python3
"""Single-queue forwarding references with the sequenced capacity generator."""
import argparse
import math
import importlib.util
import sys
import os
from pathlib import Path
import random
from statistics import median

sys.path.insert(0, str(Path(os.environ['XPM_HARNESS']) / 'reproduce/campaign'))
from run_followup import Series, ndr
spec = importlib.util.spec_from_file_location('compact_search', Path(__file__).with_name('compact-search-deadline.py'))
compact_search = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compact_search)


class BoundedSeries(Series):
    def point(self, *args, **kwargs):
        compact_search.check_deadline()
        return super().point(*args, **kwargs)
from paths import hardware_lock


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--variant', choices=('testpmd_io', 'testpmd_macswap', 'xdpsock_l2fwd', 'modern_afxdp_io'), required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--inputs', type=Path, required=True)
    parser.add_argument('--profile', type=Path, required=True)
    parser.add_argument('--binary', type=Path, required=True)
    parser.add_argument('--session', type=int, required=True)
    args = parser.parse_args()
    os.sched_setaffinity(0, {0})
    binary_env = {'testpmd_io': 'BENCH_TESTPMD_BINARY', 'testpmd_macswap': 'BENCH_TESTPMD_BINARY', 'xdpsock_l2fwd': 'BENCH_XDPSOCK_BINARY',
                  'modern_afxdp_io': 'BENCH_MODERN_TESTPMD_BINARY'}[args.variant]
    overrides = {binary_env: str(args.binary.resolve()), 'BENCH_DUT_IRQ_CPU': '23', 'BENCH_REQUIRE_ZERO_COPY_AUDIT': '0'}
    if args.variant == 'modern_afxdp_io':
        overrides['BENCH_XDP_SOCKET_AUDIT_LIB'] = os.environ['BENCH_XDP_SOCKET_AUDIT_LIB']
    sizes = [64, 128, 1024, 1518]
    random.Random(20261225 + args.session).shuffle(sizes)
    with hardware_lock():
        series = BoundedSeries(args.output, args.inputs, args.profile,
                        {'experiment': args.variant, 'session': args.session, 'frame_sizes': sizes,
                         'one_queue': True, 'pdr_loss_pct': .1, 'repetitions': 5, 'duration_seconds': 30})
        series.freeze(args.binary.resolve())
        if args.variant == 'modern_afxdp_io':
            series.freeze(Path(overrides['BENCH_XDP_SOCKET_AUDIT_LIB']))
        for size in (64, 1518):
            for rep in range(1, 4):
                try:
                    result = series.point(args.variant, size, 100000, 5, 'qualification', rep, overrides)
                except ndr.SourceCensored:
                    continue
                if ndr.loss_pass(result, 0):
                    break
                raise RuntimeError(f'{args.variant} failed zero-loss qualification at {size} B')
            else:
                raise RuntimeError(f'{args.variant} qualification remained censored at {size} B')
        for size in sizes:
            def survey(rate):
                return ndr.survey_majority(lambda rep: series.point(args.variant, size, rate, 5, 'survey', rep, overrides), .1)
            bounds = compact_search.search(survey, 8_000_000, math.floor(1e11 / ((size + 20) * 8)), .1)
            if bounds['passing_pps'] is None:
                ndr.save(args.output / f'incomplete-{size}.json', {'survey': bounds, 'attempts': []})
                continue
            rate = max(1000, int(.98 * bounds['passing_pps']))
            attempts = []
            for iteration in range(3):
                group = []
                for rep in range(1, 6):
                    for retry in range(1):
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
                if rate <= 1000:
                    ndr.save(args.output / f'incomplete-{size}.json', {'survey': bounds, 'attempts': attempts})
                    break
                rate = max(1000, int(rate * (.90 if len(group) == 5 else .8)))
            else:
                ndr.save(args.output / f'incomplete-{size}.json', {'survey': bounds, 'attempts': attempts})


if __name__ == '__main__':
    main()
