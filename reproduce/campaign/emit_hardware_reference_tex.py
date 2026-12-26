#!/usr/bin/env python3
"""Export audited single-queue reference observations and confirmed bounds."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
from statistics import median

MODES = ('testpmd_io', 'testpmd_macswap', 'xdpsock_l2fwd', 'modern_afxdp_io', 'modern_afxdp_macswap')
SIZES = (64, 128, 1024, 1518)


def read(path):
    return json.loads(path.read_text())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def capture(root, output):
    rows = []
    confirmed = set()
    for directory in sorted(root.glob('session-*/*')):
        inputs = directory / 'runs.json'
        if directory.name not in MODES or not inputs.exists():
            continue
        records = read(inputs)
        selected = set()
        for result_path in sorted(directory.glob('pdr-*.json')):
            result = read(result_path)
            group = result['attempts'][-1]['records']
            size = int(result_path.stem.split('-')[-1])
            if len(group) != 5 or (directory.name, size) in confirmed:
                raise ValueError(f'Missing or duplicate confirmed group: {result_path}')
            confirmed.add((directory.name, size))
            for value in group:
                matches = [row for row in records if row['status'] == 'valid' and row['result'] == value]
                if len(matches) != 1 or value['loss_pct'] > .1:
                    raise ValueError(f'Invalid confirmation member: {result_path}')
                selected.add(Path(matches[0]['path']).name)
        for row in records:
            if row['status'] == 'running':
                continue
            point = directory / Path(row['path']).name
            value = row.get('result', {})
            evidence_hash = row.get('evidence_sha256', '')
            if 'evidence_file' in row:
                result_path = point / row['evidence_file']
                if digest(result_path) != evidence_hash or (value and read(result_path) != value):
                    raise ValueError(f'Changed reference evidence: {point}')
            valid = row['status'] == 'valid'
            if valid and (not all(value[key] for key in ('correctness_pass', 'cleanup_verified', 'generator_rate_pass'))
                          or value['dut_queues'] != 1):
                raise ValueError(f'Unaudited reference point: {point}')
            socket_hash = ''
            audit = point / 'raw/reference-socket-audit.json'
            if valid and directory.name.startswith(('modern_afxdp', 'xdpsock')) and not read(audit)['passed']:
                raise ValueError(f'Invalid socket audit: {point}')
            if audit.is_file():
                socket_hash = digest(audit)
            metadata_path = point / 'metadata.json'
            metadata = read(metadata_path) if metadata_path.is_file() else {}
            executables = metadata.get('running_dut_executables', [])
            if valid and len(executables) != 1:
                raise ValueError(f'Unexpected reference process count: {point}')
            phase = 'pdr' if point.name in selected else ('survey' if row['label'] == 'survey' else row['label'])
            errors = '|'.join(value.get('errors', []))
            if not valid and not errors:
                errors = 'shutdown rejection' if row.get('evidence_file') == 'shutdown-rejection.json' else 'unqualified attempt'
            rows.append({'variant': directory.name, 'frame_bytes': row['size'], 'phase': phase, 'status': row['status'],
                         'repeat': row['repeat'], 'target_pps': row['rate'], 'offered_mpps': value.get('offered_mpps'),
                         'delivered_mpps': value.get('rx_mpps'), 'loss_pct': value.get('loss_pct'), 'errors': errors,
                         'source_revision': metadata.get('implementation_git_sha'),
                         'binary_sha256': executables[0]['sha256'] if len(executables) == 1 else '',
                         'socket_audit_sha256': socket_hash, 'evidence_sha256': evidence_hash,
                         'run': str(point.relative_to(root))})
    with output.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator='\n'); writer.writeheader(); writer.writerows(rows)


def emit(points, output):
    with points.open() as stream:
        rows = list(csv.DictReader(stream))
    values = {}
    for mode in MODES[1:]:
        for size in SIZES:
            trials = [r for r in rows if r['variant'] == mode and int(r['frame_bytes']) == size and r['phase'] == 'pdr' and r['status'] == 'valid']
            if trials and (len(trials) != 5 or max(float(row['loss_pct']) for row in trials) > .1):
                raise ValueError(f'Incomplete confirmation: {mode} {size}')
            values[f'hw-{mode}-{size}'] = f'{median(float(row["delivered_mpps"]) for row in trials):.3f}' if trials else r'\textemdash{}'
    for mode in ('modern_afxdp_io', 'modern_afxdp_macswap'):
        survey = [r for r in rows if r['variant'] == mode and int(r['frame_bytes']) == 1518
                  and r['phase'] == 'survey' and r['status'] == 'valid' and int(r['target_pps']) == 3000000]
        if survey:
            values[f'hw-{mode}-1518-survey-3m'] = f'{median(float(r["delivered_mpps"]) for r in survey):.3f}'
    output.write_text('% Generated from hardware-reference-points.csv.\n' + ''.join(f'\\expandafter\\def\\csname res@{key}\\endcsname{{{value}}}\n' for key, value in sorted(values.items())))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--references', type=Path, help='Raw hardware-reference acquisition tree')
    parser.add_argument('--points', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    if args.references:
        capture(args.references, args.points)
    emit(args.points, args.out)
