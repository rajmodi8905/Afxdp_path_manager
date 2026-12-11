#!/usr/bin/env python3
"""Validate the stopped chain-sweep handover and reproduce observed run summaries."""
import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import statistics

from review_ndrpdr import METRICS, require, verified_point


def summaries(base):
    state = json.loads((base / 'campaign-status.json').read_text())
    require(state['status'] == 'stopped' and state.get('auto_continue') is False,
            'Handover must record an explicitly stopped campaign')
    protocol = json.loads((base / 'source-acquisition-manifest.json').read_text())['protocol']
    plans = {(p['kind'], p['length']): p for p in protocol['plans']}
    require(all(1 <= length <= 4 for _, length in plans), 'Chain length exceeds user scope')
    records = {r['relative']: r for r in state['points']}
    require(len(records) == len(state['points']), 'Duplicate recorded point')
    for relative, record in records.items():
        path = (base / relative / record['evidence_file']).resolve()
        require(base.resolve() in path.parents, 'Evidence path escapes snapshot')
        require(hashlib.sha256(path.read_bytes()).hexdigest() == record['evidence_sha256'],
                'Evidence digest changed: ' + relative)

    def group(paths, plan, size, rate, threshold=None):
        require(len(paths) == 5 and len(set(paths)) == 5, 'Expected five distinct runs')
        points = [verified_point(base, path, records) for path in paths]
        require({p['repetition'] for p in points} == {1, 2, 3, 4, 5}, 'Wrong repetitions')
        for path, point in zip(paths, points):
            require(records[path]['identity'][:5] ==
                    [plan['kind'], plan['length'], plan['variant'], size, rate],
                    'Wrong chain acquisition identity')
            require(point['nf_count'] == plan['length'] and point['frame_size'] == size
                    and point['variant'] == plan['variant'], 'Wrong chain workload')
            if threshold is not None:
                require(point['loss_pct'] <= threshold, 'Selected PDR exceeds loss threshold')
        return points

    rows = []
    for key, case in sorted(state['cases'].items()):
        plan, size = case['plan'], case['frame_size']
        require(key == f"{plan['kind']}/{plan['length']}/{size}", 'Wrong case identity')
        require(plans.get((plan['kind'], plan['length'])) == plan, 'Unexpected core plan')
        require(size in (64, 1024), 'Unexpected frame size')
        rate = case['pdr']['rate_pps']
        require(rate is not None, 'Handover selected case has no demonstrated PDR')
        pdr = group(case['pdr']['records'], plan, size, rate, .1)
        require(case['latency_fraction_of_pdr'] == .5, 'Wrong latency reference')
        latency_rate = max(1, round(statistics.median(p['offered_mpps'] * 1e6 for p in pdr) * .5))
        latency = group(case['latency'], plan, size, latency_rate)
        for phase, requested, points in [('pdr', rate, pdr),
                                         ('latency-0.5-pdr', latency_rate, latency)]:
            row = dict(kind=plan['kind'], total_nfs=plan['length'], frame_size=size,
                       phase=phase, requested_pps=requested, repetitions=5,
                       source_limited=case['pdr']['survey']['source_limited'])
            for metric in METRICS:
                values = [point[metric] for point in points]
                require(all(isinstance(v, (float, int)) and math.isfinite(v)
                            for v in values), 'Nonfinite metric')
                row.update({metric + '_median': statistics.median(values),
                            metric + '_minimum': min(values), metric + '_maximum': max(values)})
            rows.append(row)
    return state, rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--check', action='store_true')
    action.add_argument('--write-summary', action='store_true')
    args = parser.parse_args()
    state, rows = summaries(args.base)
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    path = args.base / 'summary.csv'
    if args.write_summary:
        path.write_text(stream.getvalue())
    else:
        require(path.read_text() == stream.getvalue(), 'Published chain summary differs')
    print(f"Verified {len(state['cases'])}/22 completed cases, {len(state['points'])} "
          f"recorded point hashes and {len(rows)} five-run groups. "
          'Ranges are observed run ranges; no confidence-interval claim.')


if __name__ == '__main__':
    main()
