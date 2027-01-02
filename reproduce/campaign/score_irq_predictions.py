#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Score every registered IRQ prediction against the 25 December measurements.

The eight predictions registered first name two later sessions that were not
acquired. The 25 December adapter session began one minute before they were
written, so scoring them against it is a comparison and not a held-out test.
The five compact predictions were registered before their settings were measured.
Both sets are compared with a constant: the mean archived PDR of the program.
"""
import argparse
import csv
import json
from pathlib import Path
from statistics import mean, median

SIZES = (64, 128, 1024, 1518)


def load(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def rate(rows, variant, size):
    group = [float(r['delivered_mpps']) for r in rows
             if r['variant'] == variant and int(r['frame_bytes']) == size and r['confirmed_group'] == '1']
    if len(group) != 5:
        raise ValueError(f'Expected five confirmations for {variant} at {size} B')
    return median(group)


def by_trial_length(record):
    """Return the IRQ share of the trial length: 5 s surveys, 30 s confirmations, 100 Hz ticks."""
    return record['irq_ticks'] / (500 if 'survey' in record['path'] else 3000)


def window_check(original, compact, measured):
    """Repeat the registered calculation with demands divided by the trial length."""
    def demand(records):
        return median(1000 * by_trial_length(row) / row['mpps'] for row in records)

    factor = median(map(by_trial_length, original['pdr_factor_evidence']))
    demands = {(p['profile'], p['frame_bytes']): demand(p['calibration']) for p in original['predictions']}

    def interpolate(profile, size):
        low, high = max(s for s in SIZES if s <= size), min(s for s in SIZES if s >= size)
        start = demands[profile, low]
        return start if low == high else start + (demands[profile, high] - start) * (size - low) / (high - low)

    def error(registration):
        return mean(abs(100 * (1000 * factor / interpolate(*key) / measured[key] - 1))
                    for key in ((p['profile'], p['frame_bytes']) for p in registration['predictions']))

    shares = [by_trial_length(row) for p in original['predictions'] for row in p['calibration']]
    stages = [demand(rows) for rows in original['retrospective_64b']['evidence'].values()]
    return {'irq-window-busy-min': f'{100 * min(shares):.0f}', 'irq-window-busy-max': f'{100 * max(shares):.0f}',
            'irq-window-shared': f'{1000 * factor / sum(stages):.2f}', 'irq-window-split': f'{1000 * factor / max(stages):.2f}',
            'irq-window-original-error': f'{error(original):.1f}', 'irq-window-compact-error': f'{error(compact):.1f}'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--original', type=Path, required=True)
    parser.add_argument('--compact', type=Path, required=True)
    parser.add_argument('--trials', type=Path, required=True, help='confirmation-trials.csv')
    parser.add_argument('--archive', type=Path, required=True, help='adapter-session-trials.csv')
    parser.add_argument('--classifier-archive', type=Path, required=True, help='benchmark-update-values.csv')
    parser.add_argument('--csv', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    trials, archive = load(args.trials), load(args.archive)
    # The model takes its demands from these two acquisitions.
    redirect = [r for r in archive if r['session'] == '17-18 Dec']
    with args.classifier_archive.open() as stream:
        archived = dict(row for row in csv.reader(stream) if len(row) == 2)
    earlier = {('xpm-redirect', size): rate(redirect, 'xpm-redirect', size) for size in SIZES}
    earlier |= {('xpm-classifier', size): float(archived[f'e2-xpm-classifier-{size}']) for size in SIZES}
    constant = {profile: mean(earlier[profile, size] for size in SIZES)
                for profile in ('xpm-redirect', 'xpm-classifier')}
    # The same two baselines with the redirect rates of the next session.
    second = [r for r in archive if r['session'] == '19 Dec']
    late = earlier | {('xpm-redirect', size): rate(second, 'xpm-redirect', size) for size in SIZES}
    late_constant = {profile: mean(late[profile, size] for size in SIZES) for profile in constant}
    rows, values = [], {}
    for name, path, family in (('original', args.original, 'adapter'), ('compact', args.compact, 'model')):
        measured = [r for r in trials if r['family'] == family]
        errors, baseline, repeated = [], [], []
        for item in json.loads(path.read_text())['predictions']:
            profile, size, predicted = item['profile'], item['frame_bytes'], item['predicted_pdr_mpps']
            value = rate(measured, profile, size)
            errors.append(100 * (predicted / value - 1))
            baseline.append(100 * (constant[profile] / value - 1))
            if (profile, size) in earlier:
                repeated.append(100 * (earlier[profile, size] / value - 1))
            rows.append(dict(set=name, profile=profile, frame_bytes=size, predicted_mpps=round(predicted, 4),
                             measured_mpps=round(value, 4), error_pct=round(errors[-1], 2),
                             constant_mpps=round(constant[profile], 4), constant_error_pct=round(baseline[-1], 2)))
            values[f'irq-{name}-{profile}-{size}-predicted'] = f'{predicted:.2f}'
            values[f'irq-{name}-{profile}-{size}-measured'] = f'{value:.2f}'
            values[f'irq-{name}-{profile}-{size}-error'] = f'{errors[-1]:+.1f}'.replace('+', '$+$')
        values[f'irq-{name}-mean-error'] = f'{mean(map(abs, errors)):.1f}'
        values[f'irq-{name}-max-error'] = f'{max(map(abs, errors)):.1f}'
        values[f'irq-{name}-constant-error'] = f'{mean(map(abs, baseline)):.1f}'
        if len(repeated) == len(errors):
            # Predict each setting with its own archived rate.
            values[f'irq-{name}-archived-error'] = f'{mean(map(abs, repeated)):.1f}'
    first = [row for row in rows if row['set'] == 'original']
    values['irq-late-constant-error'] = f"{mean(abs(100 * (late_constant[r['profile']] / r['measured_mpps'] - 1)) for r in first):.1f}"
    values['irq-late-archived-error'] = f"{mean(abs(100 * (late[r['profile'], r['frame_bytes']] / r['measured_mpps'] - 1)) for r in first):.1f}"
    values |= window_check(json.loads(args.original.read_text()), json.loads(args.compact.read_text()),
                           {(row['profile'], row['frame_bytes']): row['measured_mpps'] for row in rows})
    with args.csv.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    args.out.write_text('% Generated by reproduce/campaign/score_irq_predictions.py.\n' + ''.join(
        f'\\expandafter\\def\\csname res@{key}\\endcsname{{{value}}}\n' for key, value in sorted(values.items())))


if __name__ == '__main__':
    main()
