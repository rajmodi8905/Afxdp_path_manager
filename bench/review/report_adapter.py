#!/usr/bin/env python3
"""Offline P4 analysis: campaign records -> per-system/size table and ratios.

Reads campaign-status.json of an adapter_campaign.py output, re-checks the
SHA-256 of every selected point.json, and writes p4-results.csv and
p4-results.md next to it (or under --out). For each system and frame size:
confirmed PDR (median of the five confirmation runs' delivered Mpps and the
min-max range), latency p50/p99/p99.9 at 10/50/90% of PDR (median of five
runs), cycles and cache misses per packet and active core equivalents at the
50% point, and the adapter's sampled packet-pool occupancy. Ratios are
adapter / XPM at equal frame size. No value is inferred: a missing case or
metric stays empty.
"""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import statistics


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load(base, relative, by_relative):
    record = by_relative[relative]
    path = base / relative / record['evidence_file']
    if digest(path) != record['evidence_sha256']:
        raise SystemExit('point evidence changed: ' + str(path))
    return json.loads(path.read_text()), base / relative


def median(values):
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


def summarize(base, case, by_relative):
    row = {'system': case['plan']['kind'], 'frame_size': case['frame_size'],
           'pdr_offered_pps': case['pdr'].get('rate_pps')}
    records = case['pdr'].get('records') or []
    rx = [load(base, r, by_relative)[0]['rx_mpps'] for r in records]
    row.update(pdr_rx_mpps_median=median(rx), pdr_rx_mpps_min=min(rx) if rx else None,
               pdr_rx_mpps_max=max(rx) if rx else None)
    for fraction, group in case.get('latency', {}).items():
        points = [load(base, r, by_relative) for r in group]
        tag = f"at{int(float(fraction) * 100)}"
        for metric in ('latency_p50_us', 'latency_p99_us', 'latency_p999_us', 'loss_pct'):
            row[f'{metric}_{tag}'] = median(p.get(metric) for p, _ in points)
        if fraction == '0.5':
            for metric in ('cycles_per_packet', 'cache_misses_per_packet', 'active_core_equivalents'):
                row[metric + '_at50'] = median(p.get(metric) for p, _ in points)
            occupancy = []
            for _, directory in points:
                audit = directory / 'raw/adapter-audit.json'
                if audit.exists():
                    for stage in json.loads(audit.read_text()).get('nf_stages', []):
                        if 'pool_occupancy' in stage:
                            occupancy.append(stage['pool_occupancy'])
            if occupancy:
                row['pool_in_use_mean_at50'] = median(o.get('in_use_mean') for o in occupancy)
                row['pool_in_use_max_at50'] = max(o.get('in_use_max', 0) for o in occupancy)
                row['pool_size'] = occupancy[0].get('pool_size')
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('campaign', type=Path)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    base = args.campaign.resolve()
    state = json.loads((base / 'campaign-status.json').read_text())
    by_relative = {p['relative']: p for p in state['points']}
    rows = [summarize(base, case, by_relative) for case in state['cases'].values()]
    xpm = {r['frame_size']: r for r in rows if r['system'] == 'xpm-o2a'}
    for row in rows:
        reference = xpm.get(row['frame_size'])
        for metric in ('pdr_rx_mpps_median', 'latency_p50_us_at50', 'cycles_per_packet_at50'):
            if reference and row.get(metric) is not None and reference.get(metric):
                row[metric + '_ratio_to_xpm'] = row[metric] / reference[metric]
    rows.sort(key=lambda r: (r['frame_size'], r['system']))
    out = (args.out or base).resolve()
    out.mkdir(parents=True, exist_ok=True)
    fields = sorted({key for row in rows for key in row}, key=lambda k: (k not in ('system', 'frame_size'), k))
    with (out / 'p4-results.csv').open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    lines = ['| System | Bytes | PDR Mpps (min-max) | p50 us @50% | p99 us @50% | cycles/pkt @50% | '
             'PDR / XPM |', '|---|---:|---:|---:|---:|---:|---:|']
    fmt = lambda v, f='{:.3f}': '' if v is None else f.format(v)
    for r in rows:
        lines.append(f"| {r['system']} | {r['frame_size']} | {fmt(r.get('pdr_rx_mpps_median'))} "
                     f"({fmt(r.get('pdr_rx_mpps_min'))}-{fmt(r.get('pdr_rx_mpps_max'))}) | "
                     f"{fmt(r.get('latency_p50_us_at50'), '{:.1f}')} | {fmt(r.get('latency_p99_us_at50'), '{:.1f}')} | "
                     f"{fmt(r.get('cycles_per_packet_at50'), '{:.0f}')} | {fmt(r.get('pdr_rx_mpps_median_ratio_to_xpm'), '{:.2f}')} |")
    (out / 'p4-results.md').write_text('\n'.join(lines) + '\n')
    print('\n'.join(lines))


if __name__ == '__main__':
    main()
