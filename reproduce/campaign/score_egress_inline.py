#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Export the transmit inline-copy trials and score the registered outcomes.

--capture needs the raw campaign directory, because the copy counters of the
rate-search trials are read from the saved NIC counters.
"""
import argparse
import csv
import json
from pathlib import Path
import re
from statistics import median

# id -> (flag, frames, test on the median inline share and median delivery)
RULES = {
    'P1': ('on', (192, 256), lambda share, rate: share > .8 and rate < 2.5),
    'P2': ('on', (257, 384), lambda share, rate: share < .01 and rate >= 2.9),
    'P3': ('off', (192, 256), lambda share, rate: share == 0 and rate >= 2.9),
}
FIELDS = ('system', 'flag', 'frame_bytes', 'phase', 'target_pps', 'repeat', 'offered_mpps', 'rx_mpps', 'loss_pct', 'xmit', 'inlnw',
          'mpwqe', 'full', 'run', 'evidence_sha256')
PDR_LIMIT = .1


def capture(directory):
    from run_egress_inline import egress
    rows = []
    for run in json.loads((directory / 'runs.json').read_text()):
        system, flag, phase = re.fullmatch(r'(xpm-redirect|xdpsock)-(on|off)-(\w+)', run['label']).groups()
        path = directory / Path(run['path']).name
        row = {'system': system, 'flag': flag, 'frame_bytes': run['size'], 'phase': phase, 'target_pps': run['rate'],
               'repeat': run['repeat'], 'run': path.name, 'evidence_sha256': run['evidence_sha256']}
        if run['status'] == 'valid':
            result = run['result']
            row.update({key: result[key] for key in ('offered_mpps', 'rx_mpps', 'loss_pct')}, **egress(path))
        else:
            row['phase'] = f'{phase}-{run["status"]}'
        rows.append(row)
    return rows


def capacities(rows):
    """Median offered rate of the group in which all five long trials pass."""
    groups = {}
    for row in rows:
        if re.fullmatch(r'confirm\d', row['phase']):
            groups.setdefault((row['flag'], int(row['frame_bytes']), row['phase']), []).append(row)
    return {(flag, size): median(float(r['offered_mpps']) for r in group) for (flag, size, _), group in sorted(groups.items())
            if len(group) == 5 and all(float(r['loss_pct']) <= PDR_LIMIT for r in group)}


def summarize(rows):
    groups = {}
    for row in rows:
        if row['phase'] == 'fixed' and row['loss_pct'] != '':
            groups.setdefault((row['system'], row['flag'], int(row['frame_bytes'])), []).append(row)
    return {key: {'trials': len(group),
                  'inline_share': median(int(r['inlnw']) / max(1, int(r['xmit'])) for r in group),
                  'delivered': median(float(r['rx_mpps']) for r in group),
                  'low': min(float(r['rx_mpps']) for r in group), 'high': max(float(r['rx_mpps']) for r in group)}
            for key, group in groups.items()}


def score(summary):
    verdicts = []
    for name, (flag, frames, rule) in RULES.items():
        for size in frames:
            cell = summary['xpm-redirect', flag, size]
            verdicts.append((name, flag, size, cell, rule(cell['inline_share'], cell['delivered'])))
    return verdicts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--capture', type=Path, help='raw campaign directory')
    source.add_argument('--trials', type=Path, help='previously exported CSV')
    parser.add_argument('--out', type=Path, help='CSV to write from --capture')
    parser.add_argument('--tex', type=Path)
    args = parser.parse_args()
    if args.capture:
        rows = capture(args.capture)
        if args.out:
            with args.out.open('w', newline='') as stream:
                writer = csv.DictWriter(stream, fieldnames=FIELDS, extrasaction='ignore', lineterminator='\n')
                writer.writeheader()
                writer.writerows(rows)
    else:
        with args.trials.open() as stream:
            rows = list(csv.DictReader(stream))
    summary = summarize(rows)
    for (system, flag, size), cell in sorted(summary.items()):
        print(f"{system:13} {flag:3} {size:5} B  n={cell['trials']}  inline {cell['inline_share']:.3f}  "
              f"delivered {cell['delivered']:.3f} ({cell['low']:.3f}-{cell['high']:.3f}) Mpps")
    limits = capacities(rows)
    for (flag, size), rate in limits.items():
        print(f'confirmed rate, flag {flag}, {size} B: {rate:.3f} Mpps')
    searched = [r for r in rows if r['flag'] == 'on' and r['phase'] in ('survey', 'confirm0', 'confirm1')]
    passing = [int(r['inlnw']) / int(r['xmit']) for r in searched if float(r['loss_pct']) <= PDR_LIMIT]
    lossy = [int(r['inlnw']) / int(r['xmit']) for r in searched if float(r['loss_pct']) > 3]
    capped = {size: [float(r['rx_mpps']) for r in rows if r['flag'] == 'on' and r['system'] == 'xpm-redirect' and r['loss_pct'] != ''
                     and int(r['frame_bytes']) == size and float(r['loss_pct']) > 3] for size in (192, 256)}
    print(f'flag on, copied share: {len(passing)} passing trials up to {max(passing):.3f}, {len(lossy)} trials above 3% loss from {min(lossy):.3f}')
    print('delivery once copying:', {size: (round(min(v), 3), round(max(v), 3)) for size, v in capped.items()})
    verdicts = score(summary)
    for name, flag, size, cell, passed in verdicts:
        print(f"{name} flag {flag} {size} B: {'CONFIRMED' if passed else 'REFUTED'}")
    if args.tex:
        lines = ['% Generated by score_egress_inline.py.']
        for (system, flag, size), cell in sorted(summary.items()):
            key = f'inline-{system}-{flag}-{size}'
            lines += [rf"\expandafter\def\csname res@{key}\endcsname{{{cell['delivered']:.2f}}}",
                      rf"\expandafter\def\csname res@{key}-share\endcsname{{{100 * cell['inline_share']:.0f}}}"]
        values = {f'inline-pdr-{flag}-{size}': f'{rate:.2f}' for (flag, size), rate in limits.items()}
        values |= {'inline-passing-max': f'{100 * max(passing):.0f}', 'inline-lossy-min': f'{100 * min(lossy):.0f}'}
        for size, rates in capped.items():
            values |= {f'inline-capped-{size}-min': f'{min(rates):.2f}', f'inline-capped-{size}-max': f'{max(rates):.2f}'}
        lines += [rf"\expandafter\def\csname res@{key}\endcsname{{{value}}}" for key, value in sorted(values.items())]
        lines.append(rf"\expandafter\def\csname res@inline-confirmed\endcsname{{{sum(v[-1] for v in verdicts)}}}")
        lines.append(rf"\expandafter\def\csname res@inline-registered\endcsname{{{len(verdicts)}}}")
        args.tex.write_text('\n'.join(lines) + '\n')


if __name__ == '__main__':
    main()
