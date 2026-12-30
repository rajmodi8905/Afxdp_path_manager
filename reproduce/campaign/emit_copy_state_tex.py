#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Macros of the driver-copy experiment: rates at new frame sizes and recovery after an overload.

  emit_copy_state_tex.py --trials december28-copy-states.csv --series december28-copy-series.csv \
      --descriptors december29-descriptor-sizes.csv --out copy-states.tex
The verdicts on the registered predictions come from score_copy_states.py, which reads the raw trials.
"""
import argparse
import csv
from pathlib import Path
from statistics import median

import score_descriptor_blocks as blocks
import score_descriptor_sizes as descriptors
import score_packing_counts as packing

POOL_FRAMES = 32768


def macros(trials, series):
    values = {}
    rate = {}
    for row in trials:
        if row['part'] == 'sizes':
            rate.setdefault(int(row['frame_bytes']), []).append(float(row['rx_mpps']))
    middle = {size: median(found) for size, found in rate.items()}
    for size, found in rate.items():
        values |= {f'cs-{size}': f'{middle[size]:.2f}', f'cs-{size}-min': f'{min(found):.2f}', f'cs-{size}-max': f'{max(found):.2f}'}
    line, fast = 1 / middle[256] / 4, middle[1024]
    values['cs-line-ns'] = f'{1000 * line:.0f}'
    for size in (100, 160, 224):
        by_line, by_byte = min(fast, 1 / (line * -(-size // 64))), min(fast, 256 / size * middle[256])
        values |= {f'cs-{size}-over-line': f'{100 * (middle[size] / by_line - 1):.0f}',
                   f'cs-{size}-from-byte': f'{abs(100 * (middle[size] / by_byte - 1)):.0f}'}
    sizes = [dict(row, frame_bytes=int(row['frame_bytes'])) for row in trials if row['part'] == 'sizes']
    copied = descriptors.medians(sizes)
    per_us = [copied[size]['descriptors_mps'] for size in (160, 192, 224, 256)]
    values |= {'cs-desc-us': f'{1 / descriptors.calibrate(sizes):.2f}', 'cs-desc-us-min': f'{1 / max(per_us):.2f}',
               'cs-desc-us-max': f'{1 / min(per_us):.2f}'}
    values |= {f'cs-frames-{size}': f"{copied[size]['frames']:.1f}" for size in (160, 192, 224, 256)}
    # Extra packets one second after the overload, before any later loss.
    after = {}
    for row in series:
        if row['time_ms'] == '1000':
            after[row['frame_bytes'], row['flag'], row['lead'], row['share'], row['repeat']] = int(row['extra_packets'])
    groups = {}
    for row in trials:
        if row['part'] == 'dynamics':
            groups.setdefault((row['frame_bytes'], row['flag'], row['lead'], float(row['share'])), []).append(row)
    served, stay, collapse = [], [], []
    for (size, flag, lead, share), rows in groups.items():
        name = f'cs-{size}-{round(100 * share)}'
        slow, tested = float(rows[0]['slow_pps']), float(rows[0]['tested_pps'])
        if (flag, lead) == ('on', 'overload') and share < 1:
            values[f'{name}-drain'] = f"{median(float(row['drain_ms']) for row in rows):.0f}"
            values[f'{name}-drain-model'] = f'{1000 * POOL_FRAMES / (slow - tested):.0f}'
            served += [after[size, flag, lead, row['share'], row['repeat']] for row in rows if float(row['drain_ms']) <= 1000]
        elif (flag, lead) == ('on', 'overload'):
            tails = [float(row['tail_mpps']) for row in rows]
            values |= {f'{name}-tail-min': f'{min(tails):.2f}', f'{name}-tail-max': f'{max(tails):.2f}'}
            stay += [float(row['tail_offered_mpps']) - float(row['tail_mpps']) for row in rows]
        elif (flag, lead) == ('on', 'gentle'):
            collapse += [float(row['collapse_ms']) / 1000 for row in rows]
        elif share > 1:
            values.setdefault('cs-off-loss', '0')
            worst = max(float(row['loss_after_100ms_pct']) for row in rows)
            values['cs-off-loss'] = f"{max(float(values['cs-off-loss']), worst):.3f}"
    if min(stay) <= 0:
        raise ValueError('A trial above the slow rate recovered')
    values |= {'cs-served-min': f'{min(served):,}'.replace(',', '{,}'), 'cs-served-max': f'{max(served):,}'.replace(',', '{,}'),
               'cs-served-trials': str(len(served)), 'cs-stay-trials': str(len(stay)),
               'cs-collapse-trials': str(len(collapse)), 'cs-collapse-max': f'{max(collapse):.1f}'}
    return values


def descriptor_macros(known, path):
    """The registered test of one time per descriptor, and the two times found afterwards."""
    per_us, tested, adapter = descriptors.calibrate(known), descriptors.sizes(path), descriptors.sizes(path, 'adapter-fused')
    found = descriptors.medians(tested)
    error = {size: 100 * (value['rate_mpps'] / per_us / descriptors.frames_per_descriptor(size) - 1) for size, value in found.items()}
    fast, slow = [value for size, value in error.items() if blocks.blocks(size) == 12], [abs(error[size]) for size in (128, 208)]
    packing = [abs(100 * (value['frames'] / descriptors.frames_per_descriptor(size) - 1)) for size, value in found.items() if size in (128, 176, 208, 232, 240)]
    values = {'cd-fast-min': f'{min(fast):.0f}', 'cd-fast-max': f'{max(fast):.0f}', 'cd-slow-max': f'{max(slow):.1f}', 'cd-packing-max': f'{max(packing):.1f}',
              'cd-step': f"{100 * (1 - found[232]['rate_mpps'] / found[224]['rate_mpps']):.0f}",
              'cd-rise': f"{100 * (1 - found[224]['rate_mpps'] / found[176]['rate_mpps']):.0f}"}
    values['cd-adapter-step'] = f"{100 * (1 - descriptors.medians(adapter)[232]['rate_mpps'] / descriptors.medians(adapter)[224]['rate_mpps']):.0f}"
    groups = {True: [], False: []}
    for rows in (known, tested):
        for size, times in blocks.times(rows).items():
            groups[blocks.blocks(size) == 12] += times
    for short, times in groups.items():
        name = 'cd-short' if short else 'cd-long'
        values |= {f'{name}-us': f'{median(times):.2f}', f'{name}-min': f'{min(times):.2f}', f'{name}-max': f'{max(times):.2f}', f'{name}-trials': str(len(times))}
    for size, times in blocks.times(adapter).items():
        values |= {f'cd-adapter-{size}-min': f'{min(times):.2f}', f'cd-adapter-{size}-max': f'{max(times):.2f}'}
    return values


def tested_macros(path):
    """Outcomes B1-B3: both descriptor times were fixed before these trials."""
    values, errors = {}, {}
    for name, system, sizes in (('cb', 'xpm-redirect', blocks.TESTED), ('cb-adapter', 'adapter-fused', (200, 236, 248))):
        rows = descriptors.sizes(path, system)
        found = {size: value for size, value in descriptors.medians(rows).items() if value['trials'] >= 2}
        errors[name] = [abs(100 * (found[size]['rate_mpps'] / blocks.predicted(size) - 1)) for size in sizes if size in found]
        values |= {f'{name}-error-max': f'{max(errors[name]):.1f}', f'{name}-sizes': str(len(errors[name]))}
        if name == 'cb':
            assert set(sizes) - set(found) == {136}
            shares = [100 * int(row['inlnw']) / int(row['xmit']) for row in rows if row['frame_bytes'] == 136]
            values |= {'cb-136-share-min': f'{min(shares):.0f}', 'cb-136-share-max': f'{max(shares):.0f}',
                       'cb-136-model': f'{blocks.predicted(136):.1f}', 'cb-100-model': f'{blocks.predicted(100):.1f}'}
            groups = {True: [], False: []}
            for size, times in blocks.times(rows).items():
                groups[blocks.blocks(size) == 12] += times
            for short, times in groups.items():
                key = 'cb-short' if short else 'cb-long'
                values |= {f'{key}-min': f'{min(times):.2f}', f'{key}-max': f'{max(times):.2f}', f'{key}-trials': str(len(times))}
    return values


def packing_macros(path):
    """The run of 30 December at packing counts that the model was not fitted on, and its outcome N1."""
    values, errors, tested = {}, [], set()
    for layout, (factor, cells) in packing.score(path).items():
        values[f'pack-{layout}-factor'] = '' if factor is None else f'{factor:.2f}'
        for size, (trials, share, rate, error) in cells.items():
            name = f'pack-{layout}-{size}'
            values |= {f'{name}-share': f'{100 * share:.0f}', f'{name}-trials': str(trials)}
            values |= {f'{name}-rate': r'\textemdash{}' if rate is None else f'{rate:.2f}',
                       f'{name}-error': 'open' if error is None else f'{error:+.1f}'.replace('-', '$-$')}
            if size in packing.NEW and error is not None:
                errors.append(abs(error))
                tested.add(size)
    values |= {'pack-N1': 'Open' if not errors else 'Held' if max(errors) <= packing.BOUND else 'Failed',
               'pack-cells': str(len(errors)), 'pack-sizes': str(len(tested)), 'pack-bound': str(packing.BOUND)}
    return values | ({'pack-worst': f'{max(errors):.1f}'} if errors else {})


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ('trials', 'series', 'descriptors', 'tested', 'out'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--packing', type=Path)
    args = parser.parse_args()
    trials, series = (list(csv.DictReader(path.open())) for path in (args.trials, args.series))
    known = [dict(row, frame_bytes=int(row['frame_bytes'])) for row in trials if row['part'] == 'sizes' and row['flag'] == 'on']
    values = macros(trials, series) | descriptor_macros(known, args.descriptors) | tested_macros(args.tested)
    if args.packing:
        values |= packing_macros(args.packing)
    args.out.write_text('% Generated by emit_copy_state_tex.py.\n' + ''.join(
        f'\\expandafter\\def\\csname res@{key}\\endcsname{{{value}}}\n' for key, value in sorted(values.items())))


if __name__ == '__main__':
    main()
