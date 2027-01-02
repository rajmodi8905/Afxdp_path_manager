#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Export every search and confirmation trial of the review-3 measurements.

Adapter sessions are exported by adapter_sessions.py and the inline-copy trials
by score_egress_inline.py. This script covers the forwarding references, the
OpenNetVM chains, the one-NF FLASH pair, and the capacity searches of the
inline-copy test. Trials whose generator CPU lost time to kernel work are
listed but never counted as confirmed.
"""
import argparse
import csv
import json
from pathlib import Path
from statistics import median

from audit_generator_cpus import LIMIT, stolen
from confirmation_trials import campaign, compact, read

FIELDS = ('stage', 'system', 'frame_bytes', 'phase', 'group', 'target_pps', 'trial', 'classification', 'offered_mpps',
          'delivered_mpps', 'loss_pct', 'passed', 'confirmed_group', 'generator_kernel_share', 'run', 'evidence_sha256')
ONVM = ('onvm-pmd-1nf', 'onvm-pmd-4nf')
SERIES = ('modern-loop-budget0', 'modern-loop-budget32', 'mlx5-macswap-1024', 'xdpsock-128', 'flash-native', 'egress-inline')


def share(raw):
    needed = ('paper-cpu-stat-snapshots.json', 'paper-thread-affinity.json')
    return round(stolen(raw)[1], 4) if all((raw / name).is_file() for name in needed) else ''


def series(root, name):
    """compact() expects <system>-<phase>; the single-reference runs omit the system."""
    rows = read(root / name / 'runs.json')
    if name in ('flash-native', 'egress-inline'):
        yield from compact(root, name, name)
        return
    import confirmation_trials
    original = confirmation_trials.read
    confirmation_trials.read = lambda path: [dict(row, label=f'{name}-{row["label"]}') for row in rows]
    try:
        yield from compact(root, name, name)
    finally:
        confirmation_trials.read = original


def collect(root, names, reader):
    for name in names:
        if not (root / name).is_dir():
            print(f'missing: {name}')
            continue
        rows = list(reader(root, name))
        groups = {}
        for row in rows:
            row.update(stage=name, system=row['variant'], generator_kernel_share=share(root / row['run'] / 'raw'))
            if row['phase'] == 'confirmation' and row['confirmed_group'] == 1:
                groups.setdefault((row['system'], row['frame_bytes']), []).append(row)
        for group in groups.values():
            sound = len(group) == 5 and all(row['passed'] == 1 and (row['generator_kernel_share'] or 0) <= LIMIT for row in group)
            for row in group:
                row['confirmed_group'] = int(sound)
        yield from rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--onvm-root', type=Path, help='revision-review3 in the 25 December tree')
    parser.add_argument('--root', type=Path, help='review3 in the harness clone')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    rows = []
    if args.onvm_root:
        rows += collect(args.onvm_root, ONVM, lambda root, name: campaign(root, name, name))
    if args.root:
        rows += collect(args.root, SERIES, series)
    with args.out.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS, extrasaction='ignore', lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    groups = {}
    for row in rows:
        if row['confirmed_group'] == 1:
            groups.setdefault((row['stage'], row['system'], row['frame_bytes']), []).append(float(row['delivered_mpps']))
    for key, values in sorted(groups.items()):
        print(*key, f'{median(values):.3f} Mpps', f'({min(values):.3f}-{max(values):.3f})')


if __name__ == '__main__':
    main()
