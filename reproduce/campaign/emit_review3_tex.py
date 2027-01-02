#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Generate the macros of the review-3 references and single-kind chains."""
import argparse
import csv
from pathlib import Path
from statistics import median


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trials', type=Path, required=True, help='CSV written by export_review3.py')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    with args.trials.open() as stream:
        rows = [row for row in csv.DictReader(stream) if row['classification'] == 'valid']
    values, groups, loads = {}, {}, {}
    for row in rows:
        stage, system, size = row['stage'], row['system'], int(row['frame_bytes'])
        name = stage if stage == system else f'{stage}-{system}'
        if row['confirmed_group'] == '1':
            groups.setdefault((name, size), []).append(row)
        if row['phase'] in ('survey', 'confirmation'):
            loads.setdefault((name, size, int(row['target_pps'])), []).append(row)
    for (name, size), group in groups.items():
        if len(group) != 5 or any(float(row['loss_pct']) > .1 for row in group):
            raise ValueError(f'Incomplete confirmation: {name} {size}')
        values[f'r3-{name}-{size}'] = f"{median(float(row['delivered_mpps']) for row in group):.3f}"
    # XPM relative to the baseline of the same interleaved session.
    changes = {'onvm': [], 'native': []}
    for chain, xpm, baseline, kind in (('onvm-pmd-1nf', 'onvm', 'onvm-af-xdp', 'onvm'),
                                       ('onvm-pmd-4nf', 'onvm', 'onvm-af-xdp', 'onvm'),
                                       ('flash-native', 'xpm-native', 'flash', 'native')):
        for size in (64, 1024):
            ours, other = (median(float(row['delivered_mpps']) for row in groups[f'{chain}-{system}', size])
                           for system in (xpm, baseline))
            change = 100 * (ours / other - 1)
            values[f'r3-{chain}-{size}-change'] = f'{change:.0f}'
            changes[kind].append(-change)
    for kind, group in changes.items():
        values[f'r3-{kind}-behind-min'] = f'{min(group):.0f}'
        values[f'r3-{kind}-behind-max'] = f'{max(group):.0f}'
    for budget in (0, 32):
        name = f'modern-loop-budget{budget}'
        for size in (64, 128, 1024, 1518):
            values.setdefault(f'r3-{name}-{size}', r'\textemdash{}')
        values[f'r3-{name}-64-overload'] = f"{median(float(row['delivered_mpps']) for row in loads[name, 64, 1_500_000]):.2f}"
    tried = [rate for (name, _, rate), group in loads.items() if name == 'modern-loop-budget0'
             and any(row['phase'] == 'confirmation' for row in group)]
    values['r3-modern-loop-budget0-lowest'] = f'{min(tried) / 1e6:.2f}'
    # Candidate rates of the 128-byte xdpsock search, in the order tried.
    candidates = {}
    for (name, size, rate), group in loads.items():
        if (name, size) == ('xdpsock-128', 128):
            long = [float(row['loss_pct']) for row in group if row['phase'] == 'confirmation']
            if long:
                candidates[rate] = long
    first, second, _ = sorted(candidates, reverse=True)
    values['r3-xdpsock-128-high-rate'] = f'{first / 1e6:.2f}'
    values['r3-xdpsock-128-high-passing'] = str(sum(loss <= .1 for loss in candidates[first]))
    values['r3-xdpsock-128-middle-rate'] = f'{second / 1e6:.2f}'
    values['r3-xdpsock-128-middle-passing'] = str(sum(loss <= .1 for loss in candidates[second]))
    args.out.write_text('% Generated from review3-reference-trials.csv.\n' + ''.join(
        f'\\expandafter\\def\\csname res@{key}\\endcsname{{{value}}}\n' for key, value in sorted(values.items())))


if __name__ == '__main__':
    main()
