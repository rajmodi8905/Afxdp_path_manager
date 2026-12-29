#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Time per copied transmit descriptor by its size in 64-byte blocks, and the registered outcomes B1-B3.

  score_descriptor_blocks.py TRIALS.csv... [--tested TESTED.csv]
Every file holds size trials with transmit counters. The first ones fit the two times.
The packing rule and the estimator are in score_descriptor_sizes.py.
"""
import argparse
from math import ceil
from statistics import median

import score_descriptor_sizes as d

SHORT_US, LONG_US = 1.471, 1.846      # fixed on 29 December, before the tested trials
TESTED = (120, 136, 168, 200, 216, 236, 248)


def blocks(size):
    """64-byte blocks of a descriptor that the driver closes because it is full."""
    return ceil((d.HEADER + d.packed(size) * ceil(size / d.SEGMENT)) / 4)


def predicted(size):
    return d.frames_per_descriptor(size) / (SHORT_US if blocks(size) == 12 else LONG_US)


def times(rows, least_share=.5):
    """Microseconds per copied descriptor, one value per usable trial, by size."""
    fast, found = d.fast_rate(rows), {}
    for row in rows:
        if row['frame_bytes'] <= d.COPIED_MAX and int(row['inlnw']) > least_share * int(row['xmit']):
            found.setdefault(row['frame_bytes'], []).append(1 / d.copying(row, fast)['descriptors_mps'])
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trials', nargs='+')
    parser.add_argument('--tested')
    args = parser.parse_args()
    groups = {}
    for path in args.trials:
        for size, values in times(d.sizes(path)).items():
            groups.setdefault(blocks(size) == 12, []).extend(values)
            print(f'{path}: {size} B, {blocks(size)} blocks, {[round(value, 3) for value in values]} us')
    for short, values in sorted(groups.items()):
        print('12 blocks' if short else '13-15 blocks', f'median {median(values):.3f} us, {min(values):.3f}-{max(values):.3f}, {len(values)} trials')
    if not args.tested:
        return
    errors = {}
    for system, sizes in (('xpm-redirect', TESTED), ('adapter-fused', (200, 236, 248))):
        found = d.medians(d.sizes(args.tested, system))
        for size in sizes:
            if size not in found or found[size]['trials'] < 2:
                print(f'{system} {size} B: open, fewer than two usable trials')
                continue
            value = found[size]
            errors[system, size] = 100 * (value['rate_mpps'] / predicted(size) - 1)
            print(f"{system} {size} B, {blocks(size)} blocks ({value['trials']} trials, {100 * value['share']:.0f}% copied): "
                  f"{value['rate_mpps']:.3f} Mpps, model {predicted(size):.3f} ({errors[system, size]:+.1f}%), {value['frames']:.2f} frames per descriptor")
        if system == 'xpm-redirect' and {120, 136} <= set(found):
            step = 100 * (found[136]['rate_mpps'] / found[120]['rate_mpps'] - 1)
            print(f'B2: 120 to 136 B {step:+.1f}%', 'holds' if 2 <= step <= 10 else 'REFUTED')
    for name, system, bound in (('B1', 'xpm-redirect', 5), ('B3', 'adapter-fused', 6)):
        mine = [abs(value) for (which, _), value in errors.items() if which == system]
        if mine:
            print(name, 'holds' if max(mine) <= bound else 'REFUTED', f'{len(mine)} sizes, at most {max(mine):.1f}%')


if __name__ == '__main__':
    main()
