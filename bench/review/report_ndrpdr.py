#!/usr/bin/env python3
"""Independently validate selected experiment-1 groups and export results/CDFs."""

import argparse
import csv
from contextlib import contextmanager
import fcntl
import hashlib
import json
import math
from pathlib import Path
import random
import statistics

METRICS = (
    'offered_mpps', 'rx_mpps', 'rx_wire_gbps', 'loss_pct',
    'latency_p50_us', 'latency_p95_us', 'latency_p99_us', 'latency_p999_us',
    'active_core_equivalents', 'cycles_per_packet', 'cache_misses_per_packet',
    'context_switches_per_million_packets',
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def quantile(values, fraction):
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    lower = math.floor(position)
    upper = math.ceil(position)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def interval(values, samples=10000):
    """Declared approximate percentile-bootstrap CI of a run-level median."""
    require(len(values) == 5 and all(math.isfinite(v) for v in values),
            'CI needs five finite independent run-level values')
    generator = random.Random(2544)
    draws = [statistics.median(generator.choices(values, k=5)) for _ in range(samples)]
    return statistics.median(values), quantile(draws, 0.025), quantile(draws, 0.975)


def verified_point(base, relative, records):
    require(relative in records, 'Missing acquisition record: ' + relative)
    record = records[relative]
    path = base / relative / record['evidence_file']
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    require(actual == record['evidence_sha256'], 'Evidence digest differs: ' + relative)
    require(record['classification'] == 'valid' and record['returncode'] == 0,
            'Selected censored/failed point: ' + relative)
    point = json.loads(path.read_text())
    require(all(point.get(k) is True for k in (
        'correctness_pass', 'generator_rate_pass', 'cleanup_verified'
    )), 'Selected point failed validity/restoration: ' + relative)
    require(point['duration_seconds'] == 30 and point['offered_packets'] > 0,
            'Selected point has wrong interval: ' + relative)
    require(0 <= point['received_packets'] <= point['offered_packets'], 'Packet counts: ' + relative)
    loss = (point['offered_packets'] - point['received_packets']) / point['offered_packets'] * 100
    require(abs(loss - point['loss_pct']) < 1e-9, 'Loss does not match counts: ' + relative)
    return point


def verify_group(base, paths, records, variant, size, threshold=None):
    require(len(paths) == 5 and len(set(paths)) == 5, 'Expected five independent paths')
    points = [verified_point(base, path, records) for path in paths]
    require({p['repetition'] for p in points} == {1, 2, 3, 4, 5}, 'Wrong repetition identities')
    require(all(p['variant'] == variant and p['frame_size'] == size for p in points),
            'Group workload mismatch')
    require(len({records[path]['identity'][2] for path in paths}) == 1,
            'Group requested rates differ')
    if threshold is not None:
        require(all(p['loss_pct'] <= threshold for p in points), 'Selected group exceeds loss threshold')
    return points


def summaries(base):
    state = json.loads((base / 'campaign-status.json').read_text())
    records = {r['relative']: r for r in state['points']}
    require(len(records) == len(state['points']), 'Duplicate acquisition paths')
    rows = []
    cases = []
    for key, case in sorted(state['cases'].items()):
        variant, size = case['variant'], case['frame_size']
        require(key == f'{variant}/{size}', 'Case identity mismatch')
        for phase, threshold in (('ndr', 0), ('pdr', 0.1)):
            group = case[phase]
            if group['rate_pps'] is None:
                rows.append(dict(variant=variant, frame_size=size, phase=phase,
                                 status='not_demonstrated', requested_pps=None))
                continue
            points = verify_group(base, group['records'], records, variant, size, threshold)
            row = dict(variant=variant, frame_size=size, phase=phase, status='confirmed',
                       requested_pps=group['rate_pps'], repetitions=5,
                       source_limited=group['survey']['source_limited'],
                       survey_passing_pps=group['survey']['passing_pps'],
                       survey_upper_pps=group['survey']['upper_pps'],
                       confirmation_upper_pps=group.get('confirmation_upper_pps'),
                       confirmation_upper_kind=group.get('confirmation_upper_kind'))
            for metric in METRICS:
                values = [p[metric] for p in points]
                require(all(isinstance(v, (int, float)) and math.isfinite(v) for v in values),
                        f'Undefined selected metric: {key}/{phase}/{metric}')
                median, lower, upper = interval(values)
                row.update({metric + '_median': median, metric + '_ci95_lower': lower,
                            metric + '_ci95_upper': upper,
                            metric + '_minimum': min(values), metric + '_maximum': max(values)})
            rows.append(row)
        # Newer campaigns declare their latency anchor; older ones used confirmed NDR.
        basis = case.get('latency_basis', 'fraction of confirmed NDR')
        require(basis in ('fraction of confirmed NDR', 'fraction of confirmed PDR'),
                f'Unknown latency basis: {basis}')
        anchor_phase, anchor_threshold = ('pdr', 0.1) if 'PDR' in basis else ('ndr', 0)
        if case[anchor_phase]['rate_pps'] is not None:
            require(set(case['latency']) == {'0.1', '0.5', '0.9'}, 'Missing load-relative latency group')
            anchor_points = verify_group(base, case[anchor_phase]['records'], records, variant, size,
                                         anchor_threshold)
            actual_ndr = statistics.median(p['offered_mpps'] * 1e6 for p in anchor_points)
        else:
            require(not case['latency'], 'Undefined anchor cannot define relative latency loads')
        for fraction, paths in case['latency'].items():
            points = verify_group(base, paths, records, variant, size)
            require(records[paths[0]]['identity'][2] == max(1, round(actual_ndr * float(fraction))),
                    f'Latency requested rate is not the declared fraction of actual {anchor_phase.upper()}')
            row = dict(variant=variant, frame_size=size, phase='latency-' + fraction, latency_basis=basis,
                       status='measured', requested_pps=records[paths[0]]['identity'][2], repetitions=5)
            for metric in METRICS:
                values = [p[metric] for p in points]
                require(all(isinstance(v, (int, float)) and math.isfinite(v) for v in values),
                        f'Undefined selected latency metric: {key}/{fraction}/{metric}')
                median, lower, upper = interval(values)
                row.update({metric + '_median': median, metric + '_ci95_lower': lower,
                            metric + '_ci95_upper': upper,
                            metric + '_minimum': min(values), metric + '_maximum': max(values)})
            rows.append(row)
        cases.append(case)
    return state, rows, cases


def cdfs(base, directory, cases):
    import numpy as np
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    paths = []
    for case in cases:
        if not case['latency']:
            continue
        fig, ax = plt.subplots(figsize=(6.4, 4.2), constrained_layout=True)
        cdf_rows = []
        for fraction, members in sorted(case['latency'].items()):
            runs = []
            losses = []
            for relative in members:
                folder = base / relative
                samples = np.loadtxt(folder / 'generator/latency-us.txt', ndmin=1)
                require(len(samples) > 0 and np.all(np.isfinite(samples)) and np.all(samples >= 0),
                        'Invalid raw latency samples: ' + relative)
                samples.sort()
                point = json.loads((folder / 'point.json').read_text())
                for label, percentile in (('p50', .5), ('p95', .95), ('p99', .99), ('p999', .999)):
                    observed = float(np.quantile(samples, percentile))
                    require(abs(observed - point[f'latency_{label}_us']) < 1e-5,
                            'Raw latency percentile disagrees: ' + relative + '/' + label)
                runs.append(samples)
                losses.append(point['loss_pct'])
            minimum = max(0.001, min(r[0] for r in runs))
            maximum = max(r[-1] for r in runs)
            grid = np.geomspace(minimum, max(minimum * 1.0001, maximum), 512)
            empirical = np.array([np.searchsorted(r, grid, side='right') / len(r) for r in runs])
            mean = empirical.mean(axis=0)
            random_state = np.random.default_rng(2544)
            weights = random_state.multinomial(5, [0.2] * 5, size=10000) / 5
            bootstrap = weights @ empirical
            lower, upper = np.quantile(bootstrap, [.025, .975], axis=0)
            line, = ax.plot(grid, mean, label=f'{float(fraction) * 100:g}% NDR; loss {max(losses):.4g}% max')
            ax.fill_between(grid, lower, upper, color=line.get_color(), alpha=.12)
            for x, y, lo, hi in zip(grid, mean, lower, upper):
                cdf_rows.append({'ndr_fraction': fraction, 'latency_us': x,
                                 'mean_run_cdf': y, 'bootstrap_ci95_lower': lo,
                                 'bootstrap_ci95_upper': hi})
        ax.set(xscale='log', ylim=(0, 1.005), xlabel='Generator round-trip latency (µs)',
               ylabel='Delivered-packet CDF (equal run weighting)',
               title=f"{case['variant']} — {case['frame_size']} B")
        ax.grid(True, which='both', alpha=.2)
        ax.legend(fontsize=8, loc='lower right')
        stem = f"{case['variant']}-{case['frame_size']}"
        for suffix in ('svg', 'pdf'):
            path = directory / f'{stem}.{suffix}'
            fig.savefig(path)
            paths.append(str(path))
        plt.close(fig)
        with (directory / f'{stem}.csv').open('w') as stream:
            writer = csv.DictWriter(stream, fieldnames=list(cdf_rows[0]))
            writer.writeheader()
            writer.writerows(cdf_rows)
    return paths


@contextmanager
def offline_analysis(enabled, lock_path):
    if not enabled:
        yield
        return
    require(lock_path is not None, 'CDF export requires the acquisition hardware lock path')
    with Path(lock_path).open('rb') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError('Acquisition is active; do not compute CDFs concurrently') from exc
        yield


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    parser.add_argument('--cdfs', action='store_true', help='only at a clean stopped/completed acquisition boundary')
    parser.add_argument('--hardware-lock', type=Path)
    args = parser.parse_args()
    with offline_analysis(args.cdfs, args.hardware_lock):
        base = args.base.resolve()
        state, rows, cases = summaries(base)
        directory = base / 'analysis'
        directory.mkdir(exist_ok=True)
        fields = list(dict.fromkeys(k for row in rows for k in row))
        if rows:
            with (directory / 'summary.csv').open('w') as stream:
                writer = csv.DictWriter(stream, fieldnames=fields, lineterminator='\n')
                writer.writeheader()
                writer.writerows(rows)
        figures = []
        if args.cdfs:
            require(state['status'] in ('complete', 'stopped'), 'Acquisition is not at a clean stopped/completed boundary')
            figures = cdfs(base, directory, cases)
        report = {'acquisition_status': state['status'], 'completed_size_cases': len(cases),
                  'planned_size_cases': 32, 'selected_summary_rows': len(rows),
                  'ci_method': 'approximate 95% percentile bootstrap, 10000 resamples of five independent runs',
                  'ci_scope': 'run-level measured metrics; not a CI of true NDR/PDR capacity. Rate-search brackets are reported separately.',
                  'cdf_method': 'mean per-run empirical delivered-packet CDF, equal run weights; 95% percentile bootstrap band',
                  'figures': figures, 'analysis_source_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
        (directory / 'report-status.json').write_text(json.dumps(report, indent=2, sort_keys=True) + '\n')
        print(json.dumps(report, sort_keys=True))


if __name__ == '__main__':
    main()
