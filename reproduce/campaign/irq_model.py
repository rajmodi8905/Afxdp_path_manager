#!/usr/bin/env python3
"""Fit explicit IRQ service demands using archival survey CPU ticks and register predictions."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
from statistics import median
from datetime import datetime, timezone


def tick_evidence(path, cpu, delivered_mpps):
    raw = path.read_bytes()
    snapshot = json.loads(raw)
    delta = [b - a for a, b in zip(snapshot['before'][str(cpu)], snapshot['after'][str(cpu)])]
    if min(delta) < 0 or sum(delta) == 0:
        raise ValueError(f'Invalid CPU counter snapshot {path}')
    utilization = (delta[5] + delta[6]) / sum(delta)
    return {'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest(), 'cpu': cpu,
            'irq_ticks': delta[5] + delta[6], 'all_ticks': sum(delta), 'mpps': delivered_mpps,
            'utilization': utilization, 'demand_ns': 1000 * utilization / delivered_mpps}


def policy_survey(base, kind, size):
    state = json.loads((base / 'campaign-status.json').read_text())
    eligible = []
    for row in state['points']:
        identity = row['identity']
        result = row.get('result', {})
        if (identity[0] == kind and identity[3] == size and identity[6] == 'survey'
                and row['classification'] == 'valid' and result['loss_pct'] <= .1
                and result['rx_mpps'] > 0):
            eligible.append(row)
    eligible.sort(key=lambda row: row['result']['rx_mpps'], reverse=True)
    # Use the three fastest loss-qualified short trials within 10% of the
    # fastest trial, so low-load batches do not dominate the service estimate.
    selected = [row for row in eligible[:3] if row['result']['rx_mpps'] >= .9 * eligible[0]['result']['rx_mpps']]
    return [tick_evidence(base / row['relative'] / 'raw/paper-cpu-stat-snapshots.json',
                          23, row['result']['rx_mpps']) for row in selected]


def split_evidence(rows, size):
    selected = [row for row in rows if row['label'] == f'split-{size}-survey' and row['status'] == 'valid'
                and row['result']['loss_pct'] <= .1 and row['result']['rx_mpps'] > 0]
    selected.sort(key=lambda row: row['result']['rx_mpps'], reverse=True)
    selected = [row for row in selected[:3] if row['result']['rx_mpps'] >= .9 * selected[0]['result']['rx_mpps']]
    evidence = {}
    for cpu in (22, 23):
        evidence[str(cpu)] = [tick_evidence(Path(row['path']) / 'raw/paper-cpu-stat-snapshots.json',
                            cpu, row['result']['rx_mpps']) for row in selected]
    return evidence


def fit(args):
    rows = json.loads((args.e3 / 'runs.json').read_text())
    # Obtain a PDR utilization factor from the independent 128/1024 B
    # shared-IRQ confirmation groups; the 64 B IRQ comparison is excluded.
    util = []
    for size in (128, 1024):
        for row in rows:
            if row['label'] == f'shared-{size}-confirm0' and row['status'] == 'valid' and row['result']['loss_pct'] <= .1:
                util.append(tick_evidence(Path(row['path']) / 'raw/paper-cpu-stat-snapshots.json', 23,
                                          row['result']['rx_mpps']))
    factor = median(row['utilization'] for row in util)
    predictions = []
    for profile, archive, kind in [('xpm-redirect', args.redirect, 'xpm-o2a'),
                                    ('xpm-classifier', args.classifier, 'xpm-classifier')]:
        for size in (64, 128, 1024, 1518):
            evidence = policy_survey(archive, kind, size)
            demand = median(row['demand_ns'] for row in evidence)
            predictions.append({'profile': profile, 'frame_bytes': size, 'held_out_session': [2, 3],
                                'demand_ns': demand, 'capacity_mpps': 1000 / demand,
                                'predicted_pdr_mpps': 1000 * factor / demand, 'calibration': evidence})
    split = split_evidence(rows, 64)
    demands = {cpu: median(row['demand_ns'] for row in records) for cpu, records in split.items()}
    retrospective = {'frame_bytes': 64, 'evidence': split, 'demands_ns': demands,
                     'shared_capacity_mpps': 1000 / sum(demands.values()),
                     'split_capacity_mpps': 1000 / max(demands.values()),
                     'predicted_shared_pdr_mpps': 1000 * factor / sum(demands.values()),
                     'predicted_split_pdr_mpps': 1000 * factor / max(demands.values()),
                     'archived_shared_pdr_mpps': 2.3202, 'archived_split_pdr_mpps': 4.2603,
                     'scope': 'retrospective; no unsafe split-layout rerun'}
    result = {'registered_utc': datetime.now(timezone.utc).isoformat(),
              'model': 'U_c = X sum(D_i on c); shared sums IRQ demands, split takes max; PDR factor estimated separately',
              'pdr_factor': factor, 'pdr_factor_evidence': util,
              'retrospective_64b': retrospective, 'predictions': predictions}
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + '\n')
    for row in predictions:
        print(f"{row['profile']:16} {row['frame_bytes']:4} B: {row['predicted_pdr_mpps']:.3f} Mpps")
    print('64B shared/split retrospective predictions:', round(retrospective['predicted_shared_pdr_mpps'],3), round(retrospective['predicted_split_pdr_mpps'],3))


def evaluate(args):
    registration = json.loads(args.registration.read_text())
    rows = []
    for session, directory in enumerate(args.sessions, 2):
        state = json.loads((directory / 'campaign-status.json').read_text())
        if state['status'] != 'complete' or state['started_utc'] <= registration['registered_utc']:
            raise RuntimeError('Held-out sessions must be completed and acquired after registration')
        records = {row['relative']: row for row in state['points']}
        for pred in registration['predictions']:
            case = state['cases'][f"{pred['profile']}/{pred['frame_bytes']}"]
            sample = [records[relative]['result']['rx_mpps'] for relative in case['pdr']['records']]
            measured = median(sample)
            forecast = pred['predicted_pdr_mpps']
            rows.append({'session': session, 'profile': pred['profile'], 'frame_bytes': pred['frame_bytes'],
                         'predicted_pdr_mpps': forecast, 'measured_pdr_mpps': measured,
                         'error_pct': 100 * (forecast / measured - 1)})
    with args.output.open('w') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader(); writer.writerows(rows)
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(4.5, 3.4))
    for profile, marker in [('xpm-redirect', 'o'), ('xpm-classifier', 's')]:
        subset = [row for row in rows if row['profile'] == profile]
        ax.scatter([row['measured_pdr_mpps'] for row in subset], [row['predicted_pdr_mpps'] for row in subset],
                   marker=marker, label=profile)
    upper = 1.05 * max(max(row['measured_pdr_mpps'], row['predicted_pdr_mpps']) for row in rows)
    ax.plot([0, upper], [0, upper], '--', color='gray'); ax.set(xlim=(0, upper), ylim=(0, upper),
        xlabel='Measured PDR (Mpps)', ylabel='Predicted PDR (Mpps)'); ax.legend(); fig.tight_layout()
    fig.savefig(args.output.with_suffix('.pdf'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='task', required=True)
    train = sub.add_parser('fit')
    for path in ('e3', 'redirect', 'classifier', 'output'):
        train.add_argument('--' + path, type=Path, required=True)
    test = sub.add_parser('evaluate')
    test.add_argument('--registration', type=Path, required=True)
    test.add_argument('--sessions', type=Path, nargs=2, required=True)
    test.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    (fit if args.task == 'fit' else evaluate)(args)
