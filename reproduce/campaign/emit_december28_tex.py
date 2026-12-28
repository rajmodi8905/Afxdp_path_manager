#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Generate the macros of the experiments of 28 December from december28-trials.csv.

(-wNS follows the size for added work, and -dBYTES for a scan depth.)
d28-EXPERIMENT-SYSTEM-SIZE[-wNS]-pdr, -pdr-min, -pdr-max   the five confirmed trials
d28-EXPERIMENT-SYSTEM-SIZE[-wNS]-sat, -sat-min, -sat-max   trials that lose more than 5%
d28-EXPERIMENT-SYSTEM-SIZE[-wNS]-load, -load-min, -load-max   trials at the fixed high rate of a sweep, whatever they lose
d28-EXPERIMENT-SYSTEM-SIZE-over-OTHER-pdr, -sat, -load     signed difference in percent
A system without a confirmed rate gets a dash, never an unconfirmed number.
"""
import argparse
from pathlib import Path
from statistics import median

from score_nf_cost import load, score

SHORT = {'same-program-onvm-1nf': 'onvm1', 'same-program-onvm-4nf': 'onvm4', 'same-program-native-1nf': 'native1',
         'program-cost': 'prog', 'nf-cost': 'nf', 'scan-depth': 'scan', 'real-chain-nf_router': 'route', 'real-chain-aes_encrypt': 'aes',
         'real-chain-aes-64': 'aes', 'capacity-by-cost': 'capw', 'capacity-by-size': 'caps'}
# Every ordered comparison the text may use, so that no lead is worked out by hand.
AGAINST = {'onvm1': ('onvm-af-xdp', 'xpm-classifier'), 'onvm4': ('onvm-af-xdp', 'xpm-classifier'), 'native1': ('flash', 'xpm-classifier'),
           'prog': ('adapter-dedicated', 'adapter-fused', 'xpm-classifier'), 'nf': ('copy', 'adapter-dedicated', 'adapter-fused'),
           'scan': ('xpm-copy', 'adapter-dedicated', 'adapter-fused'),
           'route': ('xpm-copy', 'adapter-dedicated', 'adapter-fused'), 'aes': ('adapter-dedicated', 'adapter-fused'),
           'capw': ('copy', 'adapter-dedicated', 'adapter-fused'), 'caps': ('copy', 'adapter-dedicated', 'adapter-fused')}
SATURATED_LOSS = 5


def macros(rows):
    groups, systems, common = {}, set(), {}
    for row in rows:
        name = SHORT.get(row['experiment'])
        if name is None or row['phase'].startswith('qualification'):
            continue
        setting = f"-w{row['added_ns']}" if int(row['added_ns'] or 0) else f"-d{row['scan_bytes']}" if row['scan_bytes'] else ''
        key = name, row['system'], int(row['frame_bytes']), setting
        systems.add(key)
        rate = float(row['delivered_mpps'])
        if row['confirmed_group'] == '1':
            groups.setdefault((*key, 'pdr'), []).append(rate)
        if float(row['loss_pct']) > SATURATED_LOSS:
            groups.setdefault((*key, 'sat'), []).append(rate)
        if row['phase'] == 'saturated':
            groups.setdefault((*key, 'load'), []).append(rate)
        if row['phase'] == 'common-load':
            for field, column in (('p50', 'p50_us'), ('p99', 'p99_us'), ('cycles', 'cycles_per_packet'), ('misses', 'cache_misses_per_packet')):
                if row[column]:
                    common.setdefault((*key, field), []).append(float(row[column]))
    values = {}

    def label(name, system, size, setting):
        return f'd28-{name}-{system}-{size}{setting}'
    for key in systems:
        for kind in ('pdr', 'sat', 'load'):
            found, text = groups.get((*key, kind)), label(*key) + '-' + kind
            if kind == 'pdr' and found and len(found) != 5:
                raise ValueError(f'Incomplete confirmation: {key}')
            values[text] = f'{median(found):.3f}' if found else r'\textemdash{}'
            if found:
                values |= {f'{text}-min': f'{min(found):.3f}', f'{text}-max': f'{max(found):.3f}', f'{text}-n': str(len(found))}
        for other in AGAINST[key[0]]:
            for kind in ('pdr', 'sat', 'load'):
                ours, theirs = groups.get((*key, kind)), groups.get((key[0], other, *key[2:], kind))
                if ours and theirs and other != key[1]:
                    change = 100 * (median(ours) / median(theirs) - 1)
                    values[f'{label(*key)}-over-{other}-{kind}'] = f'{change:+.1f}'.replace('-', '$-$')
    for (*key, field), found in common.items():
        values[f'{label(*key)}-common-{field}'] = f'{median(found):.0f}' if median(found) >= 100 else f'{median(found):.1f}'
    for name, (holds, detail) in score(rows).items():
        values[f'd28-{name}-holds'] = 'held' if holds else 'failed'
        for item, value in detail.items():
            item = '-'.join(map(str, item)) if isinstance(item, tuple) else str(item).replace('_', '-')
            values[f'd28-{name}-{item}'] = str(value).replace('-', '$-$')
    return values


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--trials', type=Path, required=True, help='CSV written by export_december28.py')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    values = macros(load(args.trials))
    args.out.write_text('% Generated from december28-trials.csv.\n' + ''.join(
        f'\\expandafter\\def\\csname res@{key}\\endcsname{{{value}}}\n' for key, value in sorted(values.items())))


if __name__ == '__main__':
    main()
