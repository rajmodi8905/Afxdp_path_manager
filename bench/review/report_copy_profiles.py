#!/usr/bin/env python3
"""Validate matched A/B groups and flat sampled-event function attribution."""

import argparse
from collections import Counter
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

from copy_profiles import RATES, SIZES
from report_ndrpdr import METRICS, interval, offline_analysis, require, verified_point


def parse_table(text):
    lost = re.findall(r'^# Total Lost Samples:\s*(\d+)\s*$', text, re.M)
    require(len(lost) == 1, 'Missing or ambiguous perf lost-sample accounting')
    require(int(lost[0]) == 0, 'Perf report contains lost samples')
    rows = []
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        columns = [column.strip() for column in line.split(';')]
        require(len(columns) == 5, 'Unexpected flat perf report columns: ' + line)
        period, samples, command, dso, symbol = columns
        require(period.isdecimal() and samples.isdecimal(), 'Noninteger sampled period/count')
        require(int(period) > 0 and int(samples) > 0, 'Empty sampled histogram entry')
        rows.append({'period': int(period), 'samples': int(samples), 'comm': command,
                     'dso': dso, 'symbol': symbol})
    require(bool(rows), 'Profile has no sampled functions')
    return rows


def export_profile(directory, expected_sha256):
    metadata = json.loads((directory / 'metadata.json').read_text())
    data = directory / 'perf.data'
    with data.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest() if hasattr(hashlib, 'file_digest') else hashlib.sha256(stream.read()).hexdigest()
    require(digest == metadata['perf_data_sha256'], 'Raw perf.data digest differs')
    require(digest == expected_sha256, 'Sample data differs from immutable acquisition evidence')
    environment = dict(os.environ, LC_ALL='C', PERF_PAGER='cat')
    report_path = directory / 'functions.txt'
    with report_path.open('w') as output, (directory / 'report.stderr').open('w') as errors:
        # --force: perf refuses a perf.data not owned by the reader; the results tree is handed
        # back to the invoking user after acquisition. Integrity is the SHA-256 check above.
        subprocess.run(['perf', 'report', '--force', '-i', str(data), '--stdio', '--header', '--no-children',
                        '--percent-limit', '0', '--stdio-color', 'never', '-t', ';',
                        '-F', 'period,sample,comm,dso,symbol'], check=True,
                       stdout=output, stderr=errors, env=environment)
    rows = parse_table(report_path.read_text())
    counts = Counter()
    pattern = re.compile(r'\bPERF_RECORD_(SAMPLE|LOST_SAMPLES|LOST|THROTTLE)\b')
    with (directory / 'dump.stderr').open('w') as errors:
        process = subprocess.Popen(['perf', 'script', '--force', '-D', '-i', str(data)],
                                   stdout=subprocess.PIPE, stderr=errors, text=True, env=environment)
        for line in process.stdout:
            counts.update(pattern.findall(line))
        require(process.wait() == 0, 'Raw perf-record inspection failed')
    require(not any(counts[key] for key in ('LOST', 'LOST_SAMPLES', 'THROTTLE')),
            'Lost or throttled sampling records are ineligible for attribution')
    require(counts['SAMPLE'] == sum(row['samples'] for row in rows),
            'Flat histogram does not reconcile with raw sample records')
    total = sum(row['period'] for row in rows)
    for row in rows:
        row['sampled_event_fraction'] = row['period'] / total
    audit = {'passed': True, 'raw_record_counts': dict(counts), 'sampled_period': total,
             'perf_data_sha256': digest, 'functions': rows, 'metadata': metadata}
    (directory / 'audit.json').write_text(json.dumps(audit, indent=2) + '\n')
    return audit


def function_identity(function):
    symbol = function['symbol']
    if function['dso'] == '[unknown]' or '[unknown]' in symbol or re.fullmatch(
            r'\[[.kK]\]\s+(?:0x)?[0-9a-fA-F]+', symbol):
        symbol = '[unresolved]'
    return function['comm'], function['dso'], symbol


def verify_group(base, members, records, kind, size, rate, event):
    require(len(members) == 5 and len(set(members)) == 5, 'Expected five independent paired A/B runs')
    points = [verified_point(base, path, records) for path in members]
    require({point['repetition'] for point in points} == {1, 2, 3, 4, 5}, 'A/B repetition mismatch')
    for path, point in zip(members, points):
        identity = records[path]['identity']
        require(identity[:3] == [kind, size, rate] and identity[-1] == event,
                'A/B build/rate/profile identity mismatch')
        require(point['frame_size'] == size and point['nf_count'] == 2
                and point['variant'] == 'combined_manager_onvm_only', 'A/B workload mismatch')
        require(point['dut_queues'] == 1 and point['generator_queues'] == 11
                and point['traffic_flows'] == 56, 'A/B queue/flow mismatch')
        require(point['instrumented_profile_run'] == bool(event),
                'Profiled data cannot enter the uninstrumented throughput group')
        if event:
            require(point['profile_event'] == event, 'A/B sampled event differs')
        require(abs(point['offered_mpps'] * 1e6 - rate) <= .01 * rate,
                'A/B actual offered rate differs by more than 1%')
        for metric, count in (('offered_mpps', 'offered_packets'), ('rx_mpps', 'received_packets')):
            require(abs(point[metric] - point[count] / point['duration_seconds'] / 1e6) < 1e-8,
                    'A/B throughput does not reconcile with packet counts')
    return points


def summarize(base, profiles):
    state = json.loads((base / 'campaign-status.json').read_text())
    records = {record['relative']: record for record in state['points']}
    require(len(records) == len(state['points']), 'Duplicate A/B acquisition paths')
    rows, gains, functions = [], [], []
    for key, case in sorted(state['cases'].items()):
        size, rate, event = case['frame_size'], case['offered_pps'], case['event']
        require(size in SIZES and rate in RATES and event in (None, 'cycles', 'cache-misses'),
                'Undeclared A/B workload')
        require(key == f"{size}/{rate}/{event or 'uninstrumented'}", 'A/B case key mismatch')
        groups = {}
        for kind in ('copy', 'zero'):
            members = case['groups'][kind]
            points = verify_group(base, members, records, kind, size, rate, event)
            groups[kind] = sorted(points, key=lambda point: point['repetition'])
            row = {'kind': kind, 'frame_size': size, 'requested_pps': rate,
                   'event': event or 'uninstrumented', 'repetitions': 5}
            for metric in METRICS:
                median, lower, upper = interval([point[metric] for point in points])
                row.update({metric + '_median': median, metric + '_ci95_lower': lower,
                            metric + '_ci95_upper': upper})
            row['loss_pct_maximum'] = max(point['loss_pct'] for point in points)
            rows.append(row)
            if event and profiles:
                by_run = []
                keys = set()
                for member, point in zip(members, points):
                    audit = export_profile(base / member / 'raw/function-profile', point['profile_perf_data_sha256'])
                    require(audit['metadata']['event'] == event, 'Wrong sampled event')
                    weights = Counter()
                    for function in audit['functions']:
                        function_key = function_identity(function)
                        weights[function_key] += function['sampled_event_fraction']
                    by_run.append((weights, point))
                    keys.update(weights)
                metric = 'cycles_per_packet' if event == 'cycles' else 'cache_misses_per_packet'
                for function_key in sorted(keys):
                    fractions = [weights[function_key] for weights, _ in by_run]
                    estimates = [weights[function_key] * point[metric] for weights, point in by_run]
                    median, lower, upper = interval(fractions)
                    estimate, estimate_lower, estimate_upper = interval(estimates)
                    command, dso, symbol = function_key
                    functions.append({'kind': kind, 'frame_size': size, 'requested_pps': rate,
                                      'event': event, 'comm': command, 'dso': dso, 'symbol': symbol,
                                      'fraction_median': median, 'fraction_ci95_lower': lower,
                                      'fraction_ci95_upper': upper, 'estimated_events_per_packet_median': estimate,
                                      'estimated_events_per_packet_ci95_lower': estimate_lower,
                                      'estimated_events_per_packet_ci95_upper': estimate_upper})
        if event is None:
            for metric in ('rx_mpps', 'cycles_per_packet', 'cache_misses_per_packet'):
                values = []
                for copy, zero in zip(groups['copy'], groups['zero']):
                    require(copy[metric] > 0, 'Undefined paired A/B percentage')
                    values.append((zero[metric] / copy[metric] - 1) * 100)
                median, lower, upper = interval(values)
                gains.append({'frame_size': size, 'requested_pps': rate, 'metric': metric,
                              'paired_zero_vs_copy_pct_median': median,
                              'paired_pct_ci95_lower': lower, 'paired_pct_ci95_upper': upper})
    return state, rows, gains, functions


def write_csv(path, rows):
    if not rows:
        return
    with path.open('w') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def plots(directory, rows, functions):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    paths = []
    for metric, ylabel in (('rx_mpps', 'Delivered throughput (Mpps)'),
                           ('cycles_per_packet', 'Aggregate cycles / delivered packet'),
                           ('cache_misses_per_packet', 'Aggregate cache misses / delivered packet')):
        fig, axes = plt.subplots(1, 2, figsize=(8.8, 3.6), constrained_layout=True)
        for ax, rate in zip(axes, RATES):
            for kind in ('copy', 'zero'):
                points = sorted((row for row in rows if row['event'] == 'uninstrumented'
                                 and row['kind'] == kind and row['requested_pps'] == rate),
                                key=lambda row: row['frame_size'])
                if not points:
                    continue
                values = [row[metric + '_median'] for row in points]
                errors = [[row[metric + '_median'] - row[metric + '_ci95_lower'] for row in points],
                          [row[metric + '_ci95_upper'] - row[metric + '_median'] for row in points]]
                ax.errorbar([row['frame_size'] for row in points], values, yerr=errors,
                            marker='o', markersize=3, capsize=2, label=kind)
            ax.set(xlabel='Frame bytes including FCS', ylabel=ylabel, xticks=SIZES,
                   title=f'{rate / 1e6:g} Mpps offered; loss retained')
            ax.grid(alpha=.2)
            ax.legend()
        fig.suptitle('Uninstrumented A/B: five runs, median and approximate 95% intervals', fontsize=10)
        for extension in ('svg', 'pdf'):
            path = directory / f'ab-{metric}.{extension}'
            fig.savefig(path)
            paths.append(str(path))
        plt.close(fig)
    for kind in ('copy', 'zero'):
        for size in (64, 1024):
            for event in ('cycles', 'cache-misses'):
                selected = sorted((row for row in functions if row['kind'] == kind
                                   and row['frame_size'] == size and row['event'] == event
                                   and row['requested_pps'] == 8000000),
                                  key=lambda row: row['fraction_median'], reverse=True)[:12]
                if not selected:
                    continue
                fig, ax = plt.subplots(figsize=(8.8, 5), constrained_layout=True)
                labels = [row['comm'] + ': ' + row['symbol'] for row in selected]
                values = [row['fraction_median'] * 100 for row in selected]
                errors = [[(row['fraction_median'] - row['fraction_ci95_lower']) * 100 for row in selected],
                          [(row['fraction_ci95_upper'] - row['fraction_median']) * 100 for row in selected]]
                ax.barh(range(len(selected)), values, xerr=errors, capsize=2)
                ax.set(yticks=range(len(selected)), yticklabels=labels,
                       xlabel=f'Sampled {event} fraction (%)',
                       title=f'{kind}, {size} B, 8 Mpps offered: top sampled functions')
                ax.tick_params(axis='y', labelsize=7)
                ax.invert_yaxis()
                ax.grid(axis='x', alpha=.2)
                for extension in ('svg', 'pdf'):
                    path = directory / f'functions-{kind}-{size}-{event}.{extension}'
                    fig.savefig(path)
                    paths.append(str(path))
                plt.close(fig)
    return paths


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    parser.add_argument('--profiles', action='store_true')
    parser.add_argument('--qualifications-only', action='store_true')
    parser.add_argument('--hardware-lock', type=Path)
    args = parser.parse_args()
    with offline_analysis(args.profiles or args.qualifications_only, args.hardware_lock):
        state = json.loads((args.base / 'campaign-status.json').read_text())
        if args.profiles or args.qualifications_only:
            require(state['status'] in ('qualified', 'complete', 'stopped'), 'Profiling analysis needs a clean boundary')
        if args.qualifications_only:
            candidates = [record for record in state['points'] if record['identity'][3] == 'qualification']
            require(len(candidates) == 12 and all(record['classification'] == 'valid' for record in candidates),
                    'Expected twelve qualified baseline/profile endpoints')
            count = 0
            for record in candidates:
                path = args.base / record['relative'] / record['evidence_file']
                require(hashlib.sha256(path.read_bytes()).hexdigest() == record['evidence_sha256'],
                        'Qualification point digest differs')
                point = json.loads(path.read_text())
                require(point['duration_seconds'] == 5 and point['offered_packets'] > 0
                        and point['offered_packets'] == point['received_packets']
                        and point['nf_count'] == 2 and all(point.get(key) is True for key in (
                            'correctness_pass', 'cleanup_verified', 'generator_rate_pass')),
                        'Qualification point does not meet the low-load gate')
                require(point['instrumented_profile_run'] == bool(record['identity'][-1]),
                        'Qualification instrumentation mode differs')
                if record['identity'][-1]:
                    audit = export_profile(args.base / record['relative'] / 'raw/function-profile',
                                           point['profile_perf_data_sha256'])
                    require(point['profile_event'] == record['identity'][-1]
                            and audit['metadata']['event'] == record['identity'][-1],
                            'Qualification sampled event differs')
                    count += 1
            print(json.dumps({'qualification_profiles_validated': count, 'overall_experiment_complete': False}))
            return
        state, rows, gains, functions = summarize(args.base, args.profiles)
        output = args.base / 'analysis'
        output.mkdir(exist_ok=True)
        write_csv(output / 'summary.csv', rows)
        write_csv(output / 'paired-gains.csv', gains)
        write_csv(output / 'function-attribution.csv', functions)
        figures = plots(output, rows, functions) if args.profiles else []
        result = {'acquisition_status': state['status'], 'completed_cases': len(state['cases']),
                  'planned_cases': 24, 'summary_rows': len(rows), 'function_rows': len(functions),
                  'profile_attribution_validated': args.profiles,
                  'figures': figures,
                  'ci_scope': 'Approximate 95% percentile bootstrap of five independent run-level medians; paired gains preserve repetition pairs.',
                  'function_scope': 'Sample-period-weighted flat IP attribution, including unresolved/kernel samples. Per-packet function costs are estimates from instrumented runs, subject to PMU skid and inlining.',
                  'throughput_scope': 'Only uninstrumented runs support primary A/B throughput claims; offered-load stress tests, not NDR.',
                  'analysis_source_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
        (output / 'report-status.json').write_text(json.dumps(result, indent=2) + '\n')
        print(json.dumps(result))


if __name__ == '__main__':
    main()
