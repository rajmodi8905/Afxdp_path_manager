#!/usr/bin/env python3
"""Prospective IRQ validation on five new size/program settings, one session."""
import argparse
import csv
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import random
import statistics
import sys


def register(original, output):
    if output.exists():
        raise RuntimeError('Do not overwrite preregistered predictions')
    archived = json.loads(original.read_text())
    rows = []
    for profile, size in [('xpm-redirect', 192), ('xpm-classifier', 192),
                          ('xpm-redirect', 384), ('xpm-classifier', 384), ('xpm-redirect', 768)]:
        anchors = sorted((row for row in archived['predictions'] if row['profile'] == profile),
                         key=lambda row: row['frame_bytes'])
        lower, upper = next((a, b) for a, b in zip(anchors, anchors[1:]) if a['frame_bytes'] < size < b['frame_bytes'])
        fraction = (size - lower['frame_bytes']) / (upper['frame_bytes'] - lower['frame_bytes'])
        demand = lower['demand_ns'] + fraction * (upper['demand_ns'] - lower['demand_ns'])
        rows.append({'profile': profile, 'frame_bytes': size, 'demand_ns': demand,
                     'predicted_pdr_mpps': 1000 * archived['pdr_factor'] / demand})
    output.write_text(json.dumps({'registered_utc': datetime.now(timezone.utc).isoformat(),
        'original_registration_sha256': hashlib.sha256(original.read_bytes()).hexdigest(),
        'model': 'Interpolate archived IRQ service demands across frame sizes, retaining the archived PDR utilization factor.',
        'scope': 'Five new single-queue, shared-IRQ settings; no repeated daily session', 'predictions': rows}, indent=2) + '\n')


def measure(registration, output, inputs, profile):
    root = Path(os.environ['XPM_HARNESS'])
    sys.path.insert(0, str(root / 'reproduce/campaign'))
    from run_followup import Series, VARIANT, ndr
    from paths import hardware_lock
    ndr.SOURCE_ERRORS.add('collector window differs from generator interval by more than 1%')
    spec = importlib.util.spec_from_file_location('compact_search', Path(__file__).with_name('compact-search-deadline.py'))
    search = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(search)
    class BoundedSeries(Series):
        def point(self, *args, **kwargs):
            search.check_deadline()
            return super().point(*args, **kwargs)

    data = json.loads(registration.read_text())
    predictions = list(data['predictions'])
    random.Random(20261225).shuffle(predictions)
    os.sched_setaffinity(0, {0})
    with hardware_lock():
        series = BoundedSeries(output, inputs, profile, {'task': 'IRQ-held-out-compact', 'one_queue': True,
            'registration_sha256': ndr.digest(registration), 'long_repetitions_per_rate': 5, 'max_confirmation_rates': 3})
        series.freeze(registration, Path(__file__).resolve())
        results = []
        for pred in predictions:
            size, kind = pred['frame_bytes'], pred['profile']
            prog = 'xdp_redirect_prog' if kind == 'xpm-redirect' else 'xdp_sock_prog'
            env = {'BENCH_XDP_PROG': prog, 'BENCH_DUT_DPDK_IRQ_CPU': '23', 'BENCH_DUT_AF_XDP_IRQ_CPU': '23'}
            seed = round(1e6 * pred['predicted_pdr_mpps'])
            def survey(rate):
                return ndr.survey_majority(lambda repeat: series.point(VARIANT, size, rate, 5, kind + '-survey', repeat, env), .1)
            bounds = search.search(survey, seed, math.floor(1e11 / ((size + 20) * 8)), .1)
            record = dict(pred, survey=bounds, confirmed=False, attempts=[])
            if bounds['passing_pps']:
                rate = max(1000, round(.98 * bounds['passing_pps']))
                for iteration in range(3):
                    group = []
                    for repeat in range(1, 6):
                        try:
                            group.append(series.point(VARIANT, size, rate, 30, f'{kind}-confirm{iteration}', repeat, env))
                        except ndr.SourceCensored:
                            continue
                    passes = sum(ndr.loss_pass(row, .1) for row in group)
                    record['attempts'].append({'rate_pps': rate, 'valid_trials': len(group), 'passing_trials': passes, 'records': group})
                    if passes == 5:
                        measured = statistics.median(row['rx_mpps'] for row in group)
                        record.update(confirmed=True, measured_pdr_mpps=measured,
                            prediction_error_pct=100 * (pred['predicted_pdr_mpps'] / measured - 1))
                        break
                    if rate <= 1000:
                        break
                    rate = max(1000, int(rate * (.90 if len(group) == 5 else .80)))
            results.append(record)
            ndr.save(output / 'heldout-results.json', results)
        with (output / 'heldout-summary.csv').open('w') as stream:
            fields = ['profile', 'frame_bytes', 'predicted_pdr_mpps', 'confirmed', 'measured_pdr_mpps', 'prediction_error_pct']
            writer = csv.DictWriter(stream, fieldnames=fields, extrasaction='ignore'); writer.writeheader(); writer.writerows(results)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='action', required=True)
    prep = sub.add_parser('register'); prep.add_argument('--original', type=Path, required=True); prep.add_argument('--output', type=Path, required=True)
    run = sub.add_parser('measure'); run.add_argument('--registration', type=Path, required=True); run.add_argument('--output', type=Path, required=True); run.add_argument('--inputs', type=Path, required=True); run.add_argument('--profile', type=Path, required=True)
    args = p.parse_args()
    if args.action == 'register':
        register(args.original, args.output)
    else:
        measure(args.registration, args.output, args.inputs, args.profile)
