#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Score run_packing_counts.py against its registered outcomes: score_packing_counts.py TRIALS.csv

The model and its two times are those of score_descriptor_blocks.py. Other cores and a
higher load may scale both times, so one factor per layout comes from the reference
sizes, and the sizes with a new packing count are the test.
"""
import argparse
from statistics import median

import score_descriptor_blocks as b
import score_descriptor_sizes as d

REFERENCE, NEW, BOUND = (128, 224, 240), (88, 112, 136, 144), 6


def score(path):
    """layout -> (factor, {size: (usable trials, median copied share, rate, error in %)})"""
    found = {}
    for name in ('shared', 'best'):
        rows = d.sizes(path, f'xpm-{name}')
        shares = {}
        for row in rows:
            shares.setdefault(row['frame_bytes'], []).append(int(row['inlnw']) / int(row['xmit']))
        usable = d.medians(rows)
        factors = [usable[size]['rate_mpps'] / b.predicted(size) for size in REFERENCE if size in usable and usable[size]['trials'] >= 2]
        factor = median(factors) if len(factors) >= 2 else None
        cells = {}
        for size in sorted(set(shares) - {1024}):
            cell = usable.get(size)
            good = cell is not None and cell['trials'] >= 2 and factor is not None
            cells[size] = (cell['trials'] if cell else 0, median(shares[size]), cell['rate_mpps'] if good else None,
                           100 * (cell['rate_mpps'] / (factor * b.predicted(size)) - 1) if good else None)
        found[name] = factor, cells
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trials')
    errors = []
    for name, (factor, cells) in score(parser.parse_args().trials).items():
        print(name, 'layout, factor', None if factor is None else round(factor, 3))
        for size, (trials, share, rate, error) in cells.items():
            kind = 'new' if size in NEW else 'reference'
            text = 'open' if error is None else f'{rate:.3f} Mpps, {error:+.1f}% from the scaled model'
            print(f'  {size} B ({kind}, {d.packed(size)} frames, {b.blocks(size)} blocks): {trials} usable trials, {100 * share:.0f}% copied, {text}')
            if kind == 'new' and error is not None:
                errors.append(abs(error))
    print('N1', 'open' if not errors else 'holds' if max(errors) <= BOUND else 'REFUTED', f'{len(errors)} cells')


if __name__ == '__main__':
    main()
