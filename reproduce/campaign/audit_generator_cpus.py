#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Find trials in which kernel work took time from a pinned generator thread.

A generator worker is pinned to its CPU and polls. If kernel threads take that
CPU, the generator delays or loses frames while the forwarder is healthy, and
the loss and latency of the trial do not describe the forwarder.
"""
import argparse
import csv
import json
from pathlib import Path

LIMIT = .05


def stolen(raw):
    """Largest kernel share on a CPU that hosts a pinned generator worker.

    The CPU of the main thread is left out. It runs control work and no traffic.
    """
    stat = json.loads((raw / 'paper-cpu-stat-snapshots.json').read_text())
    threads = json.loads((raw / 'paper-thread-affinity.json').read_text())['generator']
    control = {cpu for thread in threads if thread['pid'] == thread['tid'] for cpu in thread['measured']}
    shares = {}
    for cpu in {thread['measured'][0] for thread in threads if len(thread['measured']) == 1} - control:
        spent = [a - b for a, b in zip(stat['after'][str(cpu)], stat['before'][str(cpu)])]
        shares[cpu] = (spent[2] + spent[5] + spent[6]) / max(1, sum(spent))
    cpu = max(shares, key=shares.get)
    return cpu, shares[cpu]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('roots', type=Path, nargs='+', help='campaign directories, each audited as one row')
    parser.add_argument('--out', type=Path)
    parser.add_argument('--list', action='store_true', help='print every affected trial')
    args = parser.parse_args()
    rows = []
    for root in args.roots:
        points = [path.parent for path in root.rglob('paper-cpu-stat-snapshots.json')
                  if (path.parent / 'paper-thread-affinity.json').is_file()]
        measured = {raw: stolen(raw) for raw in points}
        affected = {raw: value for raw, value in measured.items() if value[1] > LIMIT}
        rows.append({'campaign': f'{root.parent.name}/{root.name}', 'trials': len(points), 'affected': len(affected),
                     'largest_share': round(max((v[1] for v in measured.values()), default=0), 3)})
        print(rows[-1])
        if args.list:
            for raw, (cpu, share) in sorted(affected.items()):
                print(f'  {raw.parent.relative_to(root)} cpu {cpu} {share:.2f}')
    if args.out:
        with args.out.open('w', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator='\n')
            writer.writeheader()
            writer.writerows(rows)


if __name__ == '__main__':
    main()
