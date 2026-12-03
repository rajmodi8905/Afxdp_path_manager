#!/usr/bin/env python3
"""Independently validate and summarize review experiment 2."""

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import statistics

from chain_plan import all_plans
from report_ndrpdr import METRICS, interval, offline_analysis, require, verified_point


def verified_group(base, members, records, plan, size, rate, threshold=None):
    require(len(members) == 5 and len(set(members)) == 5, 'Expected five independent chain points')
    points = [verified_point(base, relative, records) for relative in members]
    require({p['repetition'] for p in points} == {1, 2, 3, 4, 5}, 'Wrong repetition identities')
    for relative, point in zip(members, points):
        identity = records[relative]['identity']
        require(identity[:5] == [plan['kind'], plan['length'], plan['variant'], size, rate],
                'Chain acquisition identity mismatch')
        require(point['nf_count'] == plan['length'] and point['variant'] == plan['variant']
                and point['frame_size'] == size, 'Chain workload mismatch')
        if threshold is not None:
            require(point['loss_pct'] <= threshold, 'Selected PDR exceeds threshold')
    return points


def summaries(base, declared_plans=None):
    state = json.loads((base / 'campaign-status.json').read_text())
    records = {r['relative']: r for r in state['points']}
    require(len(records) == len(state['points']), 'Duplicate chain acquisition paths')
    plans = {(p['kind'], p['length']): p for p in (all_plans() if declared_plans is None else declared_plans)}
    rows = []
    for key, case in sorted(state['cases'].items()):
        p, size = case['plan'], case['frame_size']
        require(key == f"{p['kind']}/{p['length']}/{size}", 'Chain case key mismatch')
        require(plans.get((p['kind'], p['length'])) == p, 'Unexpected chain core plan')
        pdr = case['pdr']
        row = {'kind': p['kind'], 'total_nfs': p['length'], 'native_nfs': p['native_nfs'],
               'onvm_nfs': p['onvm_nfs'], 'frame_size': size, 'phase': 'pdr',
               'status': 'not_demonstrated', 'requested_pps': pdr['rate_pps']}
        if pdr['rate_pps'] is None:
            require(not case['latency'], 'Latency relative to undefined PDR')
            rows.append(row)
            continue
        points = verified_group(base, pdr['records'], records, p, size, pdr['rate_pps'], .1)
        row.update(status='confirmed', repetitions=5,
                   survey_passing_pps=pdr['survey']['passing_pps'],
                   survey_upper_pps=pdr['survey']['upper_pps'],
                   source_limited=pdr['survey']['source_limited'],
                   confirmation_upper_pps=pdr.get('confirmation_upper_pps'),
                   confirmation_upper_kind=pdr.get('confirmation_upper_kind'))
        groups = [(row, points)]
        require(case['latency_fraction_of_pdr'] == .5, 'Unexpected relative latency load')
        actual = statistics.median(point['offered_mpps'] * 1e6 for point in points)
        rate = max(1, round(actual * .5))
        latency = verified_group(base, case['latency'], records, p, size, rate)
        groups.append((dict(row, phase='latency-0.5-pdr', status='measured', requested_pps=rate), latency))
        for row, group in groups:
            for metric in METRICS:
                values = [point[metric] for point in group]
                require(all(isinstance(v, (int, float)) and math.isfinite(v) for v in values),
                        'Undefined selected chain metric: ' + metric)
                median, lower, upper = interval(values)
                row.update({metric + '_median': median, metric + '_ci95_lower': lower,
                            metric + '_ci95_upper': upper, metric + '_minimum': min(values),
                            metric + '_maximum': max(values)})
            rows.append(row)
    return state, rows


def plot(rows, output, kinds=('native', 'onvm', 'mixed-o2a'), prefix='chain',
         title='Five independent runs; median with approximate 95% bootstrap intervals'):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    figures = []
    for phase, metric, ylabel, stem in (
        ('pdr', 'rx_mpps', 'Delivered throughput at confirmed PDR (Mpps)', 'chain-throughput'),
        ('latency-0.5-pdr', 'latency_p99_us', 'p99 RTT at 50% PDR (µs)', 'chain-latency-p99'),
        ('latency-0.5-pdr', 'latency_p999_us', 'p99.9 RTT at 50% PDR (µs)', 'chain-latency-p999'),
    ):
        stem = stem.replace('chain', prefix, 1)
        fig, axes = plt.subplots(1, 2, figsize=(9, 3.8), constrained_layout=True)
        for ax, size in zip(axes, (64, 1024)):
            for kind in kinds:
                selected = sorted((r for r in rows if r['phase'] == phase and r['frame_size'] == size
                                   and r['kind'] == kind and r['status'] != 'not_demonstrated'),
                                  key=lambda r: r['total_nfs'])
                if not selected:
                    continue
                y = [r[metric + '_median'] for r in selected]
                error = [[r[metric + '_median'] - r[metric + '_ci95_lower'] for r in selected],
                         [r[metric + '_ci95_upper'] - r[metric + '_median'] for r in selected]]
                ax.errorbar([r['total_nfs'] for r in selected], y, yerr=error,
                            marker='o', markersize=3, capsize=2, label=kind)
            ax.set(xlabel='Total NF count', ylabel=ylabel, title=f'{size} B including FCS',
                   xticks=range(1, 5), xlim=(.8, 4.2))
            ax.grid(alpha=.2)
            handles, labels = ax.get_legend_handles_labels()
            if handles:
                ax.legend(handles, labels, fontsize=8)
        fig.suptitle(title, fontsize=10)
        for extension in ('svg', 'pdf'):
            path = output / f'{stem}.{extension}'
            fig.savefig(path)
            figures.append(str(path))
        plt.close(fig)
    return figures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    parser.add_argument('--plots', action='store_true')
    parser.add_argument('--hardware-lock', type=Path)
    args = parser.parse_args()
    with offline_analysis(args.plots, args.hardware_lock):
        state, rows = summaries(args.base)
        output = args.base / 'analysis'
        output.mkdir(exist_ok=True)
        if rows:
            with (output / 'summary.csv').open('w') as stream:
                writer = csv.DictWriter(stream, fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
                writer.writeheader()
                writer.writerows(rows)
        figures = []
        if args.plots:
            require(state['status'] in ('complete', 'stopped'), 'Acquisition is not at a clean boundary')
            figures = plot(rows, output)
        report = {'acquisition_status': state['status'], 'completed_cases': len(state['cases']),
                  'planned_cases': 22, 'summary_rows': len(rows), 'figures': figures,
                  'latency_scope': 'Delivered-packet RTT at 50% of confirmed PDR. Loss stays in summary.csv.',
                  'ci_scope': 'Approximate percentile-bootstrap 95% intervals for run-level medians, not true PDR capacity.',
                  'analysis_source_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
        (output / 'report-status.json').write_text(json.dumps(report, indent=2) + '\n')
        print(json.dumps(report))


if __name__ == '__main__':
    main()
