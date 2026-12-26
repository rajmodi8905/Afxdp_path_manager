#!/usr/bin/env python3
"""Single-queue forwarding references with the sequenced capacity generator."""
import argparse
import math
import json
import re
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
        try:
            return super().point(*args, **kwargs)
        except FileNotFoundError as error:
            # Series has verified complete host restoration before it tries
            # to read the measurement summary. A shutdown rejection has no
            # valid measurement and must never enter a passing group.
            row = self.rows[-1]
            path = Path(row['path'])
            log_path = path / 'point.log'
            cleanup = path / 'cleanup-followup.json'
            if (Path(error.filename).name != 'measurement-summary.json' or not cleanup.is_file()
                    or not log_path.is_file()):
                raise
            log = log_path.read_text(errors='replace')
            if not re.search(r'DUT PID \d+ (?:did not stop gracefully|exited with status (?:2|15))', log):
                raise
            if any(item['status'] not in ('removed', 'absent') for item in json.loads(cleanup.read_text())):
                raise
            evidence = path / 'shutdown-rejection.json'
            ndr.save(evidence, {'reason': 'reference shutdown was rejected', 'log_sha256': ndr.digest(log_path),
                                'cleanup_sha256': ndr.digest(cleanup), 'restoration_verified': True})
            row.update(status='source_censored', evidence_file=evidence.name, evidence_sha256=ndr.digest(evidence))
            self.flush()
            raise ndr.SourceCensored(str(path)) from error
from paths import hardware_lock


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--variant', choices=('testpmd_io', 'testpmd_macswap', 'xdpsock_l2fwd', 'modern_afxdp_io', 'modern_afxdp_macswap', 'modern_afxdp_loop'), required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--inputs', type=Path, required=True)
    parser.add_argument('--profile', type=Path, required=True)
    parser.add_argument('--binary', type=Path, required=True)
    parser.add_argument('--session', type=int, required=True)
    parser.add_argument('--sizes', type=int, nargs='+', default=[64, 128, 1024, 1518], choices=[64, 128, 1024, 1518])
    parser.add_argument('--qualification-sizes', type=int, nargs='+', default=[64, 1518], choices=[64, 128, 1024, 1518])
    parser.add_argument('--seed-pps', type=int, default=8_000_000)
    parser.add_argument('--fixed-rate-pps', type=int, help='Confirm exactly one selected rate in five trials')
    parser.add_argument('--busy-budget', type=int, default=32, help='Modern PMD busy-poll budget; 0 disables busy polling')
    parser.add_argument('--qualify-only', action='store_true')
    args = parser.parse_args()
    os.sched_setaffinity(0, {0})
    binary_env = {'testpmd_io': 'BENCH_TESTPMD_BINARY', 'testpmd_macswap': 'BENCH_TESTPMD_BINARY', 'xdpsock_l2fwd': 'BENCH_XDPSOCK_BINARY',
                  'modern_afxdp_io': 'BENCH_MODERN_TESTPMD_BINARY', 'modern_afxdp_macswap': 'BENCH_MODERN_TESTPMD_BINARY',
                  'modern_afxdp_loop': 'BENCH_MODERN_TESTPMD_BINARY'}[args.variant]
    overrides = {binary_env: str(args.binary.resolve()), 'BENCH_DUT_IRQ_CPU': '23', 'BENCH_REQUIRE_ZERO_COPY_AUDIT': '0'}
    if args.variant.startswith('modern'):
        overrides['BENCH_XDP_SOCKET_AUDIT_LIB'] = os.environ['BENCH_XDP_SOCKET_AUDIT_LIB']
        overrides['BENCH_MODERN_BUSY_BUDGET'] = str(args.busy_budget)
    sizes = list(args.sizes)
    random.Random(20261225 + args.session).shuffle(sizes)
    with hardware_lock():
        series = BoundedSeries(args.output, args.inputs, args.profile,
                        {'experiment': args.variant, 'session': args.session, 'frame_sizes': sizes,
                         'one_queue': True, 'pdr_loss_pct': .1, 'repetitions': 5, 'duration_seconds': 30,
                         'busy_budget': args.busy_budget if args.variant.startswith('modern') else None})
        series.freeze(args.binary.resolve())
        if args.variant.startswith('modern'):
            series.freeze(Path(overrides['BENCH_XDP_SOCKET_AUDIT_LIB']))
        for size in args.qualification_sizes:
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
        if args.qualify_only:
            return
        for size in sizes:
            def survey(rate):
                return ndr.survey_majority(lambda rep: series.point(args.variant, size, rate, 5, 'survey', rep, overrides), .1)
            if args.fixed_rate_pps is not None:
                if not 1000 <= args.fixed_rate_pps <= math.floor(1e11 / ((size + 20) * 8)):
                    raise ValueError('Fixed offered rate is outside the valid range')
                bounds = {'passing_pps': None, 'fixed_rate_pps': args.fixed_rate_pps}
                rate = args.fixed_rate_pps
            else:
                bounds = compact_search.search(survey, args.seed_pps, math.floor(1e11 / ((size + 20) * 8)), .1)
                if bounds['passing_pps'] is None:
                    ndr.save(args.output / f'incomplete-{size}.json', {'survey': bounds, 'attempts': []})
                    continue
                rate = max(1000, int(.98 * bounds['passing_pps']))
            attempts = []
            for iteration in range(1 if args.fixed_rate_pps is not None else 3):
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
