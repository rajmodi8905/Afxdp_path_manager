#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Score the registered copy-state predictions from the raw trials.

  score_copy_states.py RESULTS_DIR [--csv trials.csv] [--series series.csv]
RESULTS_DIR is the output of run_copy_states.py. With --csv it also writes one
row per trial, including the backlog served after the lead-in. --series writes
the packets delivered beyond the tested rate in the first second after the
lead-in, every 10 ms.
"""
import argparse
import csv
import json
from pathlib import Path
from statistics import median

POOL_FRAMES = 32768
LEAD_S = 2.0


def series(path):
    """(seconds since the first measured packet, offered, received), measured phase only."""
    rows = []
    with (Path(path) / 'raw/rx-series.csv').open() as stream:
        for row in csv.DictReader(stream):
            rows.append((int(row['monotonic_ns']) / 1e9, int(row['measured_offered']), int(row['measured_received'])))
    first = next(i for i, row in enumerate(rows) if row[1] > 0)
    # The first row with packets is up to one interval late. Its count dates the start.
    later = rows[first + 1]
    rate = (later[1] - rows[first][1]) / (later[0] - rows[first][0])
    start = rows[first][0] - rows[first][1] / rate
    return [(when - start, offered, received) for when, offered, received in rows[first:]]


def at(points, when, column):
    """Linear interpolation of a cumulative counter."""
    for one, two in zip(points, points[1:]):
        if one[0] <= when <= two[0]:
            return one[column] + (two[column] - one[column]) * (when - one[0]) / (two[0] - one[0])
    raise ValueError(f'No sample around {when:.3f} s')


def recovery(points, tested_pps, end=9.9):
    """Packets delivered beyond the tested rate after the lead-in, and when that ends."""
    base = at(points, LEAD_S, 2)
    excess = [(when - LEAD_S, received - base - tested_pps * (when - LEAD_S))
              for when, _, received in points if LEAD_S < when < end]
    settled = median(value for when, value in excess if when > end - LEAD_S - 1)
    reached = next((when for when, value in excess if value >= .9 * settled), None) if settled > 0 else None
    tail = (at(points, end, 2) - at(points, end - 4, 2)) / 4
    offered = (at(points, end, 1) - at(points, end - 4, 1)) / 4
    early = (at(points, LEAD_S + .1, 2) - at(points, LEAD_S, 2)) / .1
    after = (at(points, end, 2) - at(points, LEAD_S + .1, 2)) / (at(points, end, 1) - at(points, LEAD_S + .1, 1))
    return {'served_backlog': round(settled), 'drain_ms': None if reached is None else round(1000 * reached / .9, 1),
            'tail_mpps': tail / 1e6, 'tail_offered_mpps': offered / 1e6, 'first_100ms_mpps': early / 1e6,
            'loss_after_100ms_pct': 100 * (1 - after)}


def collapse_ms(points, tested_pps, slow_pps, end=9.9):
    """After a gentle lead-in: when delivery first stays below the tested rate."""
    limit = (tested_pps + slow_pps) / 2
    for index in range(len(points) - 5):
        one, two = points[index], points[index + 5]
        if one[0] <= LEAD_S or two[0] > end:   # only while the tested rate is offered
            continue
        if (two[2] - one[2]) / (two[0] - one[0]) < limit:
            return round(1000 * (one[0] - LEAD_S), 1)
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('results', type=Path)
    parser.add_argument('--csv', type=Path)
    parser.add_argument('--series', type=Path)
    args = parser.parse_args()
    trials = json.loads((args.results / 'trials.json').read_text())
    sizes = {}
    for row in trials:
        if row['part'] == 'sizes':
            sizes.setdefault(row['frame_bytes'], []).append(row['rx_mpps'])
    rate = {size: median(values) for size, values in sizes.items()}
    c, fast = 1 / rate[256] / 4, rate[1024]
    print(f'c = {1000 * c:.1f} ns per line, R = {fast:.3f} Mpps')
    good = True
    for size in (100, 160, 224):
        line, byte = min(fast, 1 / (c * -(-size // 64))), min(fast, 256 / (4 * c * size))
        error = 100 * (rate[size] / line - 1)
        closer = abs(rate[size] - line) < abs(rate[size] - byte)
        good &= abs(error) <= 10 and (closer or size == 100)
        print(f'S1 {size} B: measured {rate[size]:.3f}, line {line:.3f} ({error:+.1f}%), byte {byte:.3f}, closer to line: {closer}')
    print('S1', 'holds' if good else 'REFUTED')
    print(f'S2 320 B: {rate[320]:.3f} vs R {fast:.3f}', 'holds' if abs(rate[320] / fast - 1) <= .05 else 'REFUTED')
    groups, bins = {}, []
    for row in trials:
        if row['part'] != 'dynamics':
            continue
        points = series(args.results / 'points' / Path(row['path']).name if (args.results / 'points').is_dir() else row['path'])
        row.update(recovery(points, row['tested_pps']))
        base = at(points, LEAD_S, 2)
        bins += [{**{key: row[key] for key in ('frame_bytes', 'flag', 'lead', 'share', 'repeat', 'tested_pps', 'slow_pps')},
                  'time_ms': 10 * n, 'extra_packets': round(at(points, LEAD_S + .01 * n, 2) - base - row['tested_pps'] * .01 * n)}
                 for n in range(0, 101)]
        if row['lead'] == 'gentle':
            row['collapse_ms'] = collapse_ms(points, row['tested_pps'], row['slow_pps'])
        groups.setdefault((row['frame_bytes'], row['flag'], row['lead'], row['share']), []).append(row)
    verdict = {'D1': True, 'D2': True, 'D3': True}
    for (size, flag, lead, share), rows in sorted(groups.items()):
        slow = rows[0]['slow_pps']
        backlog, drain = median(r['served_backlog'] for r in rows), [r['drain_ms'] for r in rows]
        text = f'{size} B copy {flag} {lead} {share:.2f}: tail {[round(r["tail_mpps"], 3) for r in rows]} of X {slow / 1e6:.3f}'
        if lead == 'overload' and flag == 'on' and share < 1:
            expected = 1000 * POOL_FRAMES / (slow - rows[0]['tested_pps'])
            measured = median(value if value is not None else float('inf') for value in drain)
            verdict['D1'] &= abs(backlog / POOL_FRAMES - 1) <= .10 and abs(measured / expected - 1) <= .20
            text += f'; served {backlog:.0f}, drained in {measured:.0f} ms, predicted {expected:.0f}'
        elif lead == 'overload' and flag == 'on':
            verdict['D2'] &= all(abs(1e6 * r['tail_mpps'] / slow - 1) <= .03 for r in rows)
        elif lead == 'overload' and share > 1:
            verdict['D3'] &= all(r['loss_after_100ms_pct'] <= .1 for r in rows)
            text += f'; loss after 100 ms {[round(r["loss_after_100ms_pct"], 3) for r in rows]}%'
        elif lead == 'gentle':
            text += f'; collapse after {[r.get("collapse_ms") for r in rows]} ms'
        print(text)
    for name, holds in verdict.items():
        print(name, 'holds' if holds else 'REFUTED')
    if args.series and bins:
        with args.series.open('w', newline='') as stream:
            writer = csv.DictWriter(stream, list(bins[0]), lineterminator='\n')
            writer.writeheader()
            writer.writerows(bins)
    if args.csv:
        fields = ['part', 'frame_bytes', 'flag', 'lead', 'share', 'repeat', 'lead_pps', 'tested_pps', 'slow_pps', 'mean_pps',
                  'offered_mpps', 'rx_mpps', 'loss_pct', 'served_backlog', 'drain_ms', 'collapse_ms', 'first_100ms_mpps',
                  'tail_mpps', 'tail_offered_mpps', 'loss_after_100ms_pct', 'xmit', 'inlnw', 'mpwqe', 'full']
        with args.csv.open('w', newline='') as stream:
            writer = csv.DictWriter(stream, fields, extrasaction='ignore', lineterminator='\n')
            writer.writeheader()
            writer.writerows(trials)


if __name__ == '__main__':
    main()
