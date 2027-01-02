#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Export every trial of the experiments of 28 December to one CSV.

  export_december28.py --root RESULTS [--root ...] --kernel RELEASE --out trials.csv
Failed, repeated, and censored trials are kept with their state. confirmed_group
marks the five passing 30 s trials behind each confirmed rate. The dynamics
trials of run_copy_states.py have their own export, score_copy_states.py --csv.
"""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import re
from statistics import median

from audit_generator_cpus import LIMIT, stolen

LOSS_LIMIT = .1
STAGES = ('same-program-onvm-1nf', 'same-program-onvm-4nf', 'same-program-native-1nf', 'copy-states', 'program-cost',
          'nf-cost', 'scan-depth', 'capacity-by-cost', 'capacity-by-size', 'real-chain-nf_router', 'real-chain-aes_encrypt',
          'real-chain-aes-64',
          'same-program-onvm-1nf-s2', 'same-program-onvm-4nf-s2', 'same-program-native-1nf-s2', 'local-irq', 'xpm-layout',
          'xpm-layout-rest', 'xpm-layout-sizes', 'adapter-layout', 'best-layouts', 'copy-layout', 'slow-nf-layout', 'layout-session-2',
          'layout-session-2-rest', 'classifier-layout')
FIELDS = ('experiment', 'kernel', 'system', 'phase', 'frame_bytes', 'added_ns', 'scan_bytes', 'group', 'target_pps', 'seconds', 'trial',
          'state', 'offered_mpps', 'delivered_mpps', 'loss_pct', 'passed', 'confirmed_group', 'p50_us', 'p99_us',
          'cycles_per_packet', 'cache_misses_per_packet', 'generator_kernel_share', 'run', 'summary_sha256')
PHASE = re.compile(r'(.+?)-(survey|confirm\d+|common-load|saturated|overload|qualification(?:-[wd]\d+)?|[wd]\d+)(?:-try\d+)?')


def split(stage, label):
    """System and phase of a label. The copy-state labels name the part and the driver flag."""
    if stage == 'copy-states':
        part, _, flag = label.rpartition('-')
        return f'xpm-redirect-copy-{flag}', part or 'qualification'
    if stage == 'copy-layout':  # copy-shared or copy-best: the core layout
        return label, 'fixed'
    match = PHASE.fullmatch(label)
    if not match:
        raise ValueError(f'Unexpected label {label} in {stage}')
    return match[1], 'saturated' if re.fullmatch(r'[wd]\d+|overload', match[2]) else re.sub(r'-[wd]\d+$', '', match[2])


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stage_rows(root, stage, kernel):
    rows = []
    for entry in json.loads((root / stage / 'runs.json').read_text()):
        if entry['status'] == 'running':
            continue
        system, phase = split(stage, entry['label'])
        if stage == 'copy-states' and phase == 'dynamics':
            continue
        path = root / stage / Path(entry['path']).name
        summary = path / 'measurement-summary.json'
        result = json.loads(summary.read_text()) if summary.is_file() else {}
        group = int(phase[7:]) + 1 if phase.startswith('confirm') else ''
        loss = result.get('loss_pct')
        needed = [path / 'raw' / name for name in ('paper-cpu-stat-snapshots.json', 'paper-thread-affinity.json')]
        rows.append({
            'experiment': stage, 'kernel': kernel, 'system': system, 'phase': 'confirmation' if group else phase,
            'frame_bytes': entry['size'], 'added_ns': entry['env'].get('BENCH_NF_SPIN_NS', ''),
            'scan_bytes': entry['env'].get('BENCH_E5_SCAN_BYTES', ''), 'group': group,
            'target_pps': entry['rate'], 'seconds': entry['duration'], 'trial': entry['repeat'], 'state': entry['status'],
            'offered_mpps': result.get('offered_mpps', ''), 'delivered_mpps': result.get('rx_mpps', ''),
            'loss_pct': '' if loss is None else loss,
            'passed': int(loss <= LOSS_LIMIT) if entry['status'] == 'valid' else '', 'confirmed_group': '',
            'p50_us': result.get('latency_p50_us', ''), 'p99_us': result.get('latency_p99_us', ''),
            'cycles_per_packet': result.get('cycles_per_packet', ''),
            'cache_misses_per_packet': result.get('cache_misses_per_packet', ''),
            'generator_kernel_share': round(stolen(path / 'raw')[1], 4) if all(p.is_file() for p in needed) else '',
            'run': f'{stage}/{path.name}', 'summary_sha256': digest(summary) if summary.is_file() else ''})
    groups = {}
    for row in rows:
        if row['phase'] == 'confirmation' and row['state'] == 'valid':
            groups.setdefault((row['system'], row['frame_bytes'], row['added_ns'], row['scan_bytes']), {}).setdefault(row['group'], []).append(row)
    for attempts in groups.values():
        last = attempts[max(attempts)]
        sound = len(last) == 5 and all(row['passed'] == 1 and (row['generator_kernel_share'] or 0) <= LIMIT for row in last)
        for group in attempts.values():
            for row in group:
                row['confirmed_group'] = int(sound and group is last)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--root', type=Path, action='append', required=True, help='bench/results/review3 of a harness clone')
    parser.add_argument('--kernel', required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    rows = []
    for root in args.root:
        for stage in STAGES:
            if (root / stage / 'runs.json').is_file():
                rows += stage_rows(root, stage, args.kernel)
    with args.out.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, FIELDS, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    groups = {}
    for row in rows:
        if row['confirmed_group'] == 1 or row['phase'] == 'saturated' and row['state'] == 'valid':
            key = row['experiment'], row['system'], row['frame_bytes'], row['added_ns'] or row['scan_bytes'], row['phase']
            groups.setdefault(key, []).append(row['delivered_mpps'])
    for key, values in sorted(groups.items(), key=str):
        print(*key, f'{median(values):.3f} ({min(values):.3f}-{max(values):.3f})', len(values))
    states = {}
    for row in rows:
        states[row['experiment'], row['state']] = states.get((row['experiment'], row['state']), 0) + 1
    print(states)


if __name__ == '__main__':
    main()
