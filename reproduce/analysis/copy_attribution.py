#!/usr/bin/env python3
"""Paired zero-copy vs copy changes from the copy-attribution campaign (experiment 3).

Usage: copy_attribution.py CAMPAIGN_DIR OUT_DIR

Each case holds five copy and five zero-copy runs, interleaved and paired by
repetition. For every pair we compute (zero - copy) / copy; we report the median
of the five paired changes and their min-max range. Throughput comes from the
uninstrumented runs (event 'none'), cycles and cache misses per packet from the
runs profiled with that event. Writes copy-attribution.csv and copy.tex (macros).

Pairs must match exactly: same repetition number, frame size, offered rate and
profiled event, and five distinct repetitions per case. Besides the per-packet
change we report the change in aggregate events (per-packet value times delivered
rate, i.e. events per second over the same CPUs), and the absolute delivered rate
and loss of each build, so overload results are not read as CPU savings.
"""
import csv
import json
import statistics
import sys
from pathlib import Path

RUNS = 5
METRIC = {None: 'rx_mpps', 'none': 'rx_mpps', 'cycles': 'cycles_per_packet', 'cache-misses': 'cache_misses_per_packet'}
SHORT = {'rx_mpps': 'tput', 'cycles_per_packet': 'cyc', 'cache_misses_per_packet': 'llc'}


def main():
    base, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    state = json.loads((base / 'campaign-status.json').read_text())
    rows, macros = [], []
    for case in state['cases'].values():
        metric = METRIC[case['event']]
        groups = case['groups']
        if len(groups['copy']) != RUNS or len(groups['zero']) != RUNS:
            raise SystemExit(f"{case}: expected {RUNS} copy and {RUNS} zero-copy runs")
        changes, aggregate, copy_values, zero_values = [], [], [], []
        copy_rx, zero_rx, copy_loss, zero_loss, seen = [], [], [], [], set()
        for copy_rel, zero_rel in zip(groups['copy'], groups['zero']):
            copy = json.loads((base / copy_rel / 'point.json').read_text())
            zero = json.loads((base / zero_rel / 'point.json').read_text())
            for point, rel in ((copy, copy_rel), (zero, zero_rel)):
                if not point.get('correctness_pass') or not point.get('cleanup_verified'):
                    raise SystemExit(f'{rel}: not a valid run')
                if (point.get('profile_event') or 'none') != (case['event'] or 'none'):
                    raise SystemExit(f"{rel}: profiled event {point.get('profile_event')} != {case['event']}")
                if abs(point['offered_mpps'] * 1e6 - case['offered_pps']) > 0.01 * case['offered_pps']:
                    raise SystemExit(f'{rel}: offered rate does not match the case')
                if point.get('frame_size', case['frame_size']) != case['frame_size']:
                    raise SystemExit(f'{rel}: frame size does not match the case')
            if copy['repetition'] != zero['repetition'] or copy['repetition'] in seen:
                raise SystemExit(f'{copy_rel} / {zero_rel}: repetitions do not pair one to one')
            seen.add(copy['repetition'])
            copy_values.append(copy[metric])
            zero_values.append(zero[metric])
            changes.append(100.0 * (zero[metric] - copy[metric]) / copy[metric])
            if metric != 'rx_mpps':  # events per second on the same CPUs: per-packet value times delivered rate
                aggregate.append(100.0 * (zero[metric] * zero['rx_mpps'] / (copy[metric] * copy['rx_mpps']) - 1))
            copy_rx.append(copy['rx_mpps']); zero_rx.append(zero['rx_mpps'])
            copy_loss.append(copy['loss_pct']); zero_loss.append(zero['loss_pct'])
        row = {'frame_size': case['frame_size'], 'offered_mpps': case['offered_pps'] / 1e6,
               'metric': metric, 'pairs': len(changes),
               'copy_median': statistics.median(copy_values), 'zero_median': statistics.median(zero_values),
               'change_pct_median': statistics.median(changes),
               'change_pct_min': min(changes), 'change_pct_max': max(changes),
               'copy_rx_mpps': statistics.median(copy_rx), 'zero_rx_mpps': statistics.median(zero_rx),
               'copy_loss_pct': statistics.median(copy_loss), 'zero_loss_pct': statistics.median(zero_loss)}
        if aggregate:
            row.update(aggregate_change_pct_median=statistics.median(aggregate),
                       aggregate_change_pct_min=min(aggregate), aggregate_change_pct_max=max(aggregate))
        rows.append(row)
        rate = case['offered_pps'] // 1000000
        key = f"zc-{SHORT[metric]}-{case['frame_size']}-{rate}"
        for suffix, value in (('', row['change_pct_median']), ('-min', row['change_pct_min']),
                              ('-max', row['change_pct_max'])):
            macros.append(f'\\expandafter\\def\\csname res@{key}{suffix}\\endcsname{{{value:+.1f}}}')
        if aggregate:
            for suffix, value in (('', row['aggregate_change_pct_median']), ('-min', row['aggregate_change_pct_min']),
                                  ('-max', row['aggregate_change_pct_max'])):
                macros.append(f'\\expandafter\\def\\csname res@zc-agg-{SHORT[metric]}-{case["frame_size"]}-{rate}{suffix}\\endcsname{{{value:+.1f}}}')
        else:  # uninstrumented runs: absolute delivered rate and loss of each build
            for build in ('copy', 'zero'):
                macros.append(f'\\expandafter\\def\\csname res@zc-rx-{build}-{case["frame_size"]}-{rate}\\endcsname{{{row[build + "_rx_mpps"]:.2f}}}')
                macros.append(f'\\expandafter\\def\\csname res@zc-loss-{build}-{case["frame_size"]}-{rate}\\endcsname{{{row[build + "_loss_pct"]:.0f}}}')
    for rate in sorted({int(r['offered_mpps']) for r in rows}):  # ranges across frame sizes, for the text
        tput = [r for r in rows if int(r['offered_mpps']) == rate and r['metric'] == 'rx_mpps']
        for build in ('copy', 'zero'):
            losses = [r[build + '_loss_pct'] for r in tput]
            if losses:
                macros.append(f'\\expandafter\\def\\csname res@zc-loss-{build}-min-{rate}\\endcsname{{{min(losses):.0f}}}')
                macros.append(f'\\expandafter\\def\\csname res@zc-loss-{build}-max-{rate}\\endcsname{{{max(losses):.0f}}}')
        for metric in ('cycles_per_packet', 'cache_misses_per_packet'):
            agg = [r['aggregate_change_pct_median'] for r in rows
                   if int(r['offered_mpps']) == rate and r['metric'] == metric]
            if agg:
                short = SHORT[metric]
                d = 1 if short == 'cyc' else 0  # same precision at both ends of a range
                macros.append(f'\\expandafter\\def\\csname res@zc-agg-{short}-absmin-{rate}\\endcsname{{{min(abs(v) for v in agg):.{d}f}}}')
                macros.append(f'\\expandafter\\def\\csname res@zc-agg-{short}-absmax-{rate}\\endcsname{{{max(abs(v) for v in agg):.{d}f}}}')
        for metric, short in SHORT.items():  # unsigned ranges of the per-packet changes, for running text
            per = [r['change_pct_median'] for r in rows
                   if int(r['offered_mpps']) == rate and r['metric'] == metric]
            if per:
                digits = 1 if short == 'cyc' else 0  # cycles change by under 1% at equal goodput
                macros.append(f'\\expandafter\\def\\csname res@zc-{short}-absmin-{rate}\\endcsname{{{min(abs(v) for v in per):.{digits}f}}}')
                macros.append(f'\\expandafter\\def\\csname res@zc-{short}-absmax-{rate}\\endcsname{{{max(abs(v) for v in per):.{digits}f}}}')
    rows.sort(key=lambda r: (r['offered_mpps'], r['frame_size'], r['metric']))
    with (out / 'copy-attribution.csv').open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        writer.writeheader()
        writer.writerows(rows)
    (out / 'copy.tex').write_text('% Generated by paper/analysis/copy_attribution.py; do not edit.\n'
                                  + '\n'.join(sorted(macros)) + '\n')
    for row in rows:
        print(f"{row['frame_size']:>5} B {row['offered_mpps']:.0f} Mpps {row['metric']:<24} "
              f"{row['change_pct_median']:+6.1f}% [{row['change_pct_min']:+6.1f}, {row['change_pct_max']:+6.1f}]")


if __name__ == '__main__':
    main()
