#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Compare redirect-only XPM with the ONVM adapters in every acquisition.

Every acquisition measured the same four systems. This script publishes the
confirmation trials of all but the 25 December one, which is in
confirmation-trials.csv, and writes the manuscript values for each session,
together with the fixed-rate replay. --append adds one raw session to the
published trials without needing the older raw campaigns.
"""
import argparse
import csv
import json
from pathlib import Path
from statistics import median

LOSS_LIMIT = .1
SIZES = (64, 128, 1024, 1518)
ADAPTERS = ('adapter-dedicated', 'adapter-fused')
FIELDS = ('session', 'variant', 'frame_bytes', 'phase', 'group', 'target_pps', 'trial', 'offered_mpps',
          'delivered_mpps', 'loss_pct', 'passed', 'confirmed_group', 'run', 'evidence_sha256')


def export(directory, session, names, surveys=()):
    state = json.loads((directory / 'campaign-status.json').read_text())
    points = {row['relative']: row for row in state['points']}

    def record(variant, size, phase, group, number, row, confirmed):
        result = row['result']
        return dict(zip(FIELDS, (session, variant, size, phase, group, row['identity'][4], number,
                                 result['offered_mpps'], result['rx_mpps'], result['loss_pct'],
                                 int(result['loss_pct'] <= LOSS_LIMIT), confirmed,
                                 f'{directory.parent.name}/{directory.name}/{row["relative"]}', row['evidence_sha256'])))

    for case in state['cases'].values():
        kind, size, pdr = case['plan']['kind'], case['frame_size'], case['pdr']
        if kind not in names:
            continue
        attempts = pdr.get('attempts') or [{'records': pdr['records']}]
        for number, group in enumerate(attempts, 1):
            confirmed = int(group['records'] == pdr['records'])
            for index, relative in enumerate(group['records'], 1):
                if points[relative]['classification'] == 'valid':
                    yield record(names[kind], size, 'confirmation', number, index, points[relative], confirmed)
    for row in state['points']:
        identity = row['identity']
        if (row['classification'] == 'valid' and len(identity) > 6 and identity[6] == 'survey'
                and (identity[0], identity[3]) in surveys):
            yield record(names[identity[0]], identity[3], 'survey', '', identity[7], row, '')


def capture(args):
    adapters = {name: name for name in ADAPTERS}
    rows = list(export(args.first_adapters, '17-18 Dec', adapters))
    rows += export(args.first_redirect, '17-18 Dec', {'xpm-o2a': 'xpm-redirect'})
    rows += export(args.second, '19 Dec', adapters | {'xpm-redirect': 'xpm-redirect'}, {('xpm-redirect', 64)})
    with args.points.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def append(path, label, directory):
    rows = load(path)
    if any(row['session'] == label for row in rows):
        raise SystemExit(f'{label} is already in {path}')
    names = {name: name for name in (*ADAPTERS, 'xpm-redirect', 'xpm-classifier')}
    rows += export(directory, label, names)
    with path.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def load(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def confirmed(rows, variant, size):
    group = [r for r in rows if r['variant'] == variant and int(r['frame_bytes']) == size and r['confirmed_group'] == '1']
    if len(group) != 5 or any(r['passed'] != '1' for r in group):
        raise ValueError(f'Expected five passing confirmations for {variant} at {size} B')
    return median(float(r['delivered_mpps']) for r in group)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--first-redirect', type=Path, help='Raw 18 December redirect-only campaign')
    parser.add_argument('--first-adapters', type=Path, help='Raw 17 December adapter campaign')
    parser.add_argument('--second', type=Path, help='Raw 19 December interleaved campaign')
    parser.add_argument('--append', nargs=2, metavar=('SESSION', 'DIR'), help='Raw session to add to --points')
    parser.add_argument('--points', type=Path, required=True)
    parser.add_argument('--latest', type=Path, help='confirmation-trials.csv')
    parser.add_argument('--december28', type=Path, help='december28-trials.csv, with the sessions of 28 and 29 December')
    parser.add_argument('--replay', type=Path, help='redirect-replay-points.csv')
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    if args.second:
        capture(args)
    if args.append:
        append(args.points, args.append[0], Path(args.append[1]))
    if not args.out:
        return
    history = load(args.points)
    latest = [r for r in load(args.latest) if r['family'] == 'adapter']
    sessions = {'a': [r for r in history if r['session'] == '17-18 Dec'],
                'b': [r for r in history if r['session'] == '19 Dec'], 'c': latest}
    later = [label for label in dict.fromkeys(r['session'] for r in history) if label not in ('17-18 Dec', '19 Dec')]
    for key, label in zip('de', later, strict=True):
        sessions[key] = [r for r in history if r['session'] == label]
    if args.december28:
        sessions['f'] = [dict(r, variant='xpm-redirect' if r['system'] == 'transfer' else r['system']) for r in load(args.december28)
                         if r['experiment'] == 'capacity-by-size' and r['state'] == 'valid']
        # The arms of the interrupt test that keep the shared placement, at 64 and 1518 B.
        remote = {'xpm-remote': 'xpm-redirect', 'dedicated-remote': 'adapter-dedicated', 'fused-remote': 'adapter-fused'}
        sessions['g'] = [dict(r, variant=remote[r['system']]) for r in load(args.december28)
                         if r['experiment'] == 'local-irq' and r['system'] in remote and r['state'] == 'valid']
    values, leads, rates = {}, {size: [] for size in SIZES}, {size: [] for size in SIZES}
    for key, rows in sessions.items():
        for size in SIZES:
            if not any(int(r['frame_bytes']) == size for r in rows):
                continue   # not measured, or the host stopped before this size
            xpm = confirmed(rows, 'xpm-redirect', size)
            for name in ADAPTERS:
                values[f'sess-{key}-{name}-{size}'] = f'{confirmed(rows, name, size):.2f}'
            best = max(confirmed(rows, name, size) for name in ADAPTERS)
            values[f'sess-{key}-xpm-{size}'] = f'{xpm:.2f}'
            values[f'sess-{key}-adapter-{size}'] = f'{best:.2f}'
            leads[size].append(100 * (xpm / best - 1))
            rates[size].append((xpm, best))
            if key in 'de':
                values[f'sess-{key}-classifier-{size}'] = f"{confirmed(rows, 'xpm-classifier', size):.2f}"
            values[f'sess-{key}-lead-{size}'] = f'{100 * (xpm / best - 1):+.1f}'.replace('+', '$+$')
    values['sess-count'] = str(len(sessions))
    for size, lead in leads.items():
        values[f'sess-wins-{size}'] = str(sum(value > 0 for value in lead))
        values[f'sess-of-{size}'] = str(len(lead))
        for index, name in enumerate(('xpm', 'adapter')):
            both = [pair[index] for pair in rates[size]]
            values[f'sess-range-{name}-{size}'] = f'{min(both):.2f}--{max(both):.2f}'
        values[f'sess-median-{size}'] = f'{median(lead):+.1f}'.replace('+', '$+$')
    # The lowest survey rate that failed bounds the 19 December search at 64 B.
    failing = min((r for r in sessions['b'] if r['phase'] == 'survey' and r['passed'] == '0'),
                  key=lambda r: int(r['target_pps']))
    values['sess-b-cap-rate'] = f'{int(failing["target_pps"]) / 1e6:.2f}'
    values['sess-b-cap-loss'] = f'{float(failing["loss_pct"]):.2f}'
    for system in ('xpm-redirect', 'adapter-fused'):
        for size in SIZES:
            trials = [r for r in load(args.replay) if r['system'] == system and int(r['bytes']) == size
                      and r['isolate_other_irqs'] in ('1', 'True', 'true') and r['target_pps'] != '3500000']
            if len(trials) != 5:
                raise ValueError(f'Expected five replay trials for {system} at {size} B')
            values[f'sess-replay-{system}-{size}'] = str(sum(r['passes_0.1pct'] in ('1', 'True', 'true') for r in trials))
            values[f'sess-replay-rate-{size}'] = f'{int(trials[0]["target_pps"]) / 1e6:.2f}'
    args.out.write_text('% Generated by reproduce/campaign/adapter_sessions.py.\n' + ''.join(
        f'\\expandafter\\def\\csname res@{key}\\endcsname{{{value}}}\n' for key, value in sorted(values.items())))


if __name__ == '__main__':
    main()
