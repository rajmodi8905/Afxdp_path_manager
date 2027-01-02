#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Score the matched crash test of 29 December against its registered predictions and generate its macros.

  emit_matched_crash_tex.py --trials matched-crash/trials.json [--polling crash-polling/trials.json] --out matched-crash.tex
mc-CASE-resumed, -of            trials that resumed delivery, trials
mc-CASE-gap, -gap-min, -gap-max receive gap in ms of the trials that resumed (seconds with -s)
mc-CASE-held                    buffers held at the end beyond those in use before the signal
mc-M1 ... mc-M5                 held, failed, or open
CASE is xpm, stock-term, stock-kill, or supervised.
mq-CASE-... and mq-Q1 ... mq-Q3 are the same for the run with equal polling intervals of
30 December, where CASE is xpm, polling, or one of them with -term or -kill.
"""
import argparse
import json
from pathlib import Path
from statistics import median

CASES = {'xpm': [('xpm', 'SIGTERM'), ('xpm', 'SIGKILL')], 'xpm-term': [('xpm', 'SIGTERM')], 'xpm-kill': [('xpm', 'SIGKILL')],
         'stock-term': [('adapter-stock', 'SIGTERM')], 'stock-kill': [('adapter-stock', 'SIGKILL')],
         'supervised': [('adapter-supervised', 'SIGKILL')]}

POLLING = {name if signal is None else f'{name}-{signal[3:].lower()}': [(system, one) for one in ('SIGTERM', 'SIGKILL') if signal in (None, one)]
           for name, system in (('xpm', 'xpm'), ('polling', 'adapter-polling')) for signal in (None, 'SIGTERM', 'SIGKILL')}


def select(rows, case, cases=CASES):
    return [row for row in rows if (row['system'], row['signal']) in cases[case]]


def polling(rows):
    """Macros of the run with equal polling intervals, and its registered outcomes Q1 to Q3."""
    values, middle = {}, {}
    for case in POLLING:
        found = select(rows, case, POLLING)
        gaps = [row['gap_ms'] for row in found if row['resumed']]
        values |= {f'mq-{case}-resumed': str(len(gaps)), f'mq-{case}-of': str(len(found))}
        if gaps:
            middle[case] = median(gaps)
            values |= {f'mq-{case}-gap': f'{median(gaps):.0f}', f'mq-{case}-gap-min': f'{min(gaps):.0f}', f'mq-{case}-gap-max': f'{max(gaps):.0f}'}
    complete = all(len(select(rows, case, POLLING)) == 10 for case in ('xpm', 'polling')) and {'xpm', 'polling'} <= set(middle)
    outcome = {'Q1': values['mq-polling-resumed'] == '10'}
    if complete:
        ratio = middle['polling'] / middle['xpm']
        values['mq-gap-ratio'] = f'{ratio:.1f}'
        outcome |= {'Q2': 50 <= middle['polling'] <= 300, 'Q3': 1 / 2 < ratio < 2}
    return values | {f'mq-{name}': ('Held' if outcome.get(name) else 'Failed') if complete else 'Open' for name in ('Q1', 'Q2', 'Q3')}


def held(row):
    before, after = row.get('buffers_in_use_before'), row.get('buffers_in_use_after')
    return None if before is None or after is None else after - before


def score(rows):
    """M1 to M5 as registered: True, False, or None when a case is incomplete."""
    def all_resume(case, count, low, high):
        found = select(rows, case)
        if len(found) != count:
            return None
        return all(row['resumed'] for row in found) and low <= median(row['gap_ms'] for row in found) <= high

    def pools(case, test):
        found = [held(row) for row in select(rows, case)]
        return None if len(found) != 5 or None in found else all(map(test, found))
    first = all_resume('xpm', 10, 80, 200)
    killed = select(rows, 'stock-kill')
    returns = [pools('stock-term', lambda left: left <= 512), pools('supervised', lambda left: left <= 512),
               pools('stock-kill', lambda left: left >= 8000)]
    return {'M1': first and all(row['recovery_verified'] for row in select(rows, 'xpm')),
            'M2': all_resume('stock-term', 5, 1500, 4500),
            'M3': None if len(killed) != 5 else not any(row['resumed'] for row in killed),
            'M4': all_resume('supervised', 5, 1500, 4500),
            'M5': None if None in returns else all(returns)}


def macros(rows):
    values = {}
    for case in CASES:
        found = select(rows, case)
        gaps = [row['gap_ms'] for row in found if row['resumed']]
        left = [value for value in map(held, found) if value is not None]
        values |= {f'mc-{case}-resumed': str(len(gaps)), f'mc-{case}-of': str(len(found))}
        if gaps:
            for name, value in (('gap', median(gaps)), ('gap-min', min(gaps)), ('gap-max', max(gaps))):
                values |= {f'mc-{case}-{name}': f'{value:.0f}', f'mc-{case}-{name}-s': f'{value / 1000:.1f}'}
        if left:
            values |= {f'mc-{case}-held': f'{median(left):,.0f}'.replace(',', '{,}'), f'mc-{case}-held-min': f'{min(left):,.0f}'.replace(',', '{,}')}
    fast, slow = ([row['gap_ms'] for row in select(rows, case) if row['resumed']] for case in ('xpm-kill', 'supervised'))
    if fast and slow:
        values['mc-gap-ratio'] = f'{median(slow) / median(fast):.0f}'
    outcome = {True: 'Held', False: 'Failed', None: 'Open'}
    return values | {f'mc-{name}': outcome[holds] for name, holds in score(rows).items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--trials', type=Path, required=True)
    parser.add_argument('--polling', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    values = macros(json.loads(args.trials.read_text())) | (polling(json.loads(args.polling.read_text())) if args.polling else {})
    args.out.write_text('% Generated by reproduce/campaign/emit_matched_crash_tex.py. Do not edit.\n' + ''.join(
        f'\\expandafter\\def\\csname res@{name}\\endcsname{{{value}}}\n' for name, value in sorted(values.items())))
    print({name: value for name, value in values.items() if name[:4] in ('mc-M', 'mq-Q')})


if __name__ == '__main__':
    main()
