#!/usr/bin/env python3
"""Extract confirmed single-session review measurements and manuscript macros."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import random
from statistics import median

from summarize_priority import estimate


def read(path):
    return json.loads(path.read_text())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def point(root, directory, row, family, variant, size, phase, repeat, prediction=None):
    record = read(directory / row['evidence_file'])
    if digest(directory / row['evidence_file']) != row['evidence_sha256'] or record != row['result']:
        raise ValueError(f'Changed measurement: {directory}')
    if not all(record[k] for k in ('correctness_pass', 'cleanup_verified', 'generator_rate_pass')) or record['dut_queues'] != 1:
        raise ValueError(f'Unaudited single-queue point: {directory}')
    if phase == 'pdr' and record['loss_pct'] > .1:
        raise ValueError(f'Nonpassing confirmation: {directory}')
    metadata = read(directory / 'metadata.json')
    return {'family': family, 'variant': variant, 'frame_bytes': size, 'phase': phase, 'repeat': repeat,
            'target_pps': row['rate'] if 'rate' in row else row['identity'][4],
            'offered_mpps': record['offered_mpps'], 'delivered_mpps': record['rx_mpps'],
            'loss_pct': record['loss_pct'], 'cycles_per_packet': record['cycles_per_packet'],
            'cache_misses_per_packet': record['cache_misses_per_packet'], 'p99_us': record['latency_p99_us'],
            'prediction_mpps': prediction, 'source_revision': metadata.get('implementation_git_sha'),
            'run': str(directory.relative_to(root)), 'evidence_sha256': row['evidence_sha256']}


def campaign(root, name, family, expected, rows):
    directory = root / name
    state = read(directory / 'campaign-status.json')
    if state['status'] != 'complete' or len(state['cases']) != expected:
        raise ValueError(f'Incomplete {family} campaign')
    indexed = {row['relative']: row for row in state['points']}
    for case in state['cases'].values():
        refs = case['pdr']['records']
        if len(refs) != 5:
            raise ValueError(f'Incomplete five-trial {family} confirmation')
        for phase, selections in [('pdr', refs), ('common', case.get('common_load_records', case.get('latency', [])))]:
            for repeat, relative in enumerate(selections, 1):
                rows.append(point(root, directory / relative, indexed[relative], family, case['plan']['kind'],
                                  case['frame_size'], phase, repeat))


def series_points(root, directory, family, variant, size, selected, rows, prediction=None):
    records = read(directory / 'runs.json')
    if len(selected) != 5:
        raise ValueError(f'Incomplete five-trial {family} confirmation')
    for repeat, result in enumerate(selected, 1):
        matches = [row for row in records if row['status'] == 'valid' and row['result'] == result]
        if len(matches) != 1:
            raise ValueError(f'Ambiguous {family} confirmation record')
        row = matches[0]
        rows.append(point(root, directory / Path(row['path']).name, row, family, variant, size, 'pdr', repeat, prediction))


def capture(root, out):
    rows = []
    campaign(root, 'e2-session-1', 'adapter', 16, rows)
    campaign(root, 'matched-session-1', 'one-nf', 4, rows)
    copy = root / 'copy-transfer'
    for size in (64, 128, 256, 512, 1518):
        results = read(copy / f'copy-transfer-{size}-pdr.json')
        for mode, data in results.items():
            series_points(root, copy, 'copy', mode, size, data['attempts'][-1]['records'], rows)
    model = root / 'irq-model-compact'
    results = read(model / 'heldout-results.json')
    if len(results) != 5 or not all(row['confirmed'] for row in results):
        raise ValueError('Incomplete model validation')
    for data in results:
        series_points(root, model, 'model', data['profile'], data['frame_bytes'], data['attempts'][-1]['records'], rows,
                      data['predicted_pdr_mpps'])
    for row in read(model / 'runs.json'):
        if row['status'] == 'valid' and row['label'].endswith('-survey'):
            profile = row['label'].removesuffix('-survey')
            prediction = next(r['predicted_pdr_mpps'] for r in results if r['profile'] == profile and r['frame_bytes'] == row['size'])
            rows.append(point(root, model / Path(row['path']).name, row, 'model', profile, row['size'], 'survey', row['repeat'], prediction))
    with out.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator='\n'); writer.writeheader(); writer.writerows(rows)


def emit(inputs, out):
    with inputs.open() as stream:
        rows = list(csv.DictReader(stream))
    values = {}
    def select(family, variant, size, phase='pdr'):
        records = [r for r in rows if r['family'] == family and r['variant'] == variant and int(r['frame_bytes']) == size and r['phase'] == phase]
        if len(records) != 5:
            raise ValueError(f'Expected five records for {family}/{variant}/{size}/{phase}')
        return records
    def med(records, field):
        return median(float(row[field]) for row in records)
    rng = random.Random(20261225)
    interval_widths = []
    for variant in ('adapter-dedicated', 'adapter-fused', 'xpm-classifier', 'xpm-redirect'):
        for size in (64, 128, 1024, 1518):
            records = select('adapter', variant, size)
            delivered = [float(row["delivered_mpps"]) for row in records]
            value, low, high = estimate([delivered], rng)
            interval_widths.append(high - low)
            values[f'compact-{variant}-{size}'] = f'{value:.3f}'
        common = select('adapter', variant, 1518, 'common')
        values[f'compact-{variant}-1518-cycles'] = f'{med(common, "cycles_per_packet") / 1000:.1f}'
    cycles = {v: med(select('adapter', v, 1518, 'common'), 'cycles_per_packet') for v in ('xpm-redirect', 'adapter-fused')}
    values['compact-cycles-ratio'] = f'{cycles["xpm-redirect"] / cycles["adapter-fused"]:.1f}'
    for size in (64, 1024):
        values[f'compact-stock-ratio-{size}'] = '{:.1f}'.format(
            med(select('one-nf', 'stock-onvm', size), 'delivered_mpps') / med(select('one-nf', 'onvm', size), 'delivered_mpps'))
    values['compact-adapter-max-ci-width'] = f'{max(interval_widths):.4f}'
    values['compact-common-1518'] = f'{med(select("adapter", "xpm-redirect", 1518, "common"), "offered_mpps"):.3f}'
    for variant in ('onvm', 'stock-onvm'):
        for size in (64, 1024):
            values[f'compact-{variant}-1-{size}'] = f'{med(select("one-nf", variant, size), "delivered_mpps"):.3f}'
    for mode in ('copy', 'transfer'):
        for size in (64, 128, 256, 512, 1518):
            values[f'compact-{mode}-{size}'] = f'{med(select("copy", mode, size), "delivered_mpps"):.3f}'
    for profile, size in [('xpm-redirect', 192), ('xpm-classifier', 192), ('xpm-redirect', 384), ('xpm-classifier', 384), ('xpm-redirect', 768)]:
        records = select('model', profile, size)
        measured, prediction = med(records, 'delivered_mpps'), med(records, 'prediction_mpps')
        values[f'compact-model-{profile}-{size}-measured'] = f'{measured:.3f}'
        values[f'compact-model-{profile}-{size}-predicted'] = f'{prediction:.3f}'
        values[f'compact-model-{profile}-{size}-error'] = f'{100 * abs(prediction / measured - 1):.1f}'
        if size == 192:
            surveys = {}
            for row in rows:
                if row['family'] == 'model' and row['variant'] == profile and int(row['frame_bytes']) == size and row['phase'] == 'survey':
                    surveys.setdefault(int(row['target_pps']), []).append(float(row['loss_pct']) <= .1)
            passing = max(rate for rate, verdicts in surveys.items() if verdicts.count(True) >= 2)
            upper = min(rate for rate, verdicts in surveys.items() if rate > passing and verdicts.count(False) >= 2)
            values[f'compact-model-{profile}-{size}-survey-upper'] = f'{upper / 1e6:.3f}'
    out.write_text('% Generated from compact-review-points.csv.\n' + ''.join(f'\\expandafter\\def\\csname res@{key}\\endcsname{{{value}}}\n' for key, value in sorted(values.items())))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture', type=Path, help='Original compact acquisition directory')
    parser.add_argument('--points', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    if args.capture:
        capture(args.capture, args.points)
    emit(args.points, args.out)
