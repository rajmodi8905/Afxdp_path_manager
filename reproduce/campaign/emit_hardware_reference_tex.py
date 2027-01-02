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


def collector(references, output):
    """Compare frames that reached the generator's ports with frames its collector counted."""
    rows = []
    for inputs in sorted(references.glob('session-*/*/runs.json')):
        for row in read(inputs):
            directory = inputs.parent / Path(row['path']).name
            accounting = directory / 'raw/paper-physical-accounting.json'
            if row['status'] != 'valid' or not accounting.is_file():
                continue
            record = read(accounting)
            def physical(side, counter):
                return sum(port[counter] for name, port in record['physical_deltas'].items() if name.startswith(side))
            rows.append({'variant': inputs.parent.name, 'frame_bytes': row['size'], 'phase': row['label'],
                         'target_pps': row['rate'], 'repeat': row['repeat'],
                         'dut_rx_phy': physical('DUT', 'rx_packets_phy'), 'dut_tx_phy': physical('DUT', 'tx_packets_phy'),
                         'generator_rx_phy': physical('GEN', 'rx_packets_phy'),
                         'collector_received': record['controlled_received_measured'],
                         'accounting_sha256': digest(accounting), 'run': str(directory.relative_to(references))})
    with output.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator='\n'); writer.writeheader(); writer.writerows(rows)


def collection_ratios(path):
    """Collected share of the arriving frames above the 100 kpps qualification rate."""
    shares = {True: [], False: []}
    with path.open() as stream:
        for row in csv.DictReader(stream):
            if int(row['target_pps']) > 100000:
                unchanged = row['variant'] == 'modern_afxdp_io'
                shares[unchanged].append(100 * int(row['collector_received']) / int(row['generator_rx_phy']))
    return shares[True], shares[False]


def emit(points, output, accounting=None, stalled=None):
    with points.open() as stream:
        rows = list(csv.DictReader(stream))
    if stalled:
        # In these runs a kernel loop held the CPU of a generator thread, so
        # their loss does not describe the forwarder.
        with stalled.open() as stream:
            excluded = {row['run'] for row in csv.DictReader(stream)}
        if missing := excluded - {row['run'] for row in rows}:
            raise ValueError(f'Unknown stalled runs: {sorted(missing)[:3]}')
        rows = [row for row in rows if row['run'] not in excluded]
    values = {}
    if accounting:
        unchanged, rewritten = collection_ratios(accounting)
        values['hw-collected-io-min'] = f'{min(unchanged):.0f}'
        values['hw-collected-io-max'] = f'{max(unchanged):.0f}'
        values['hw-collected-other-median'] = f'{median(rewritten):.0f}'
    for size in SIZES:
        verdicts = {}
        for row in rows:
            if (row['variant'], row['phase'], row['status']) == ('xdpsock_l2fwd', 'survey', 'valid') and int(row['frame_bytes']) == size:
                verdicts.setdefault(int(row['target_pps']), []).append(float(row['loss_pct']) <= .1)
        if not any(group.count(True) >= 2 for group in verdicts.values()):
            continue
        passing = max(rate for rate, group in verdicts.items() if group.count(True) >= 2)
        failing = min(rate for rate, group in verdicts.items() if rate > passing and group.count(False) >= 2)
        values[f'hw-xdpsock-{size}-survey-pass'] = f'{passing / 1e6:.3f}'
        values[f'hw-xdpsock-{size}-survey-fail'] = f'{failing / 1e6:.3f}'
    survey = [float(r['delivered_mpps']) for r in rows if r['variant'] == 'modern_afxdp_macswap' and r['phase'] == 'survey'
              and r['status'] == 'valid' and int(r['frame_bytes']) == 64 and int(r['target_pps']) == 3000000]
    if survey:
        values['hw-modern_afxdp_macswap-64-survey-3m'] = f'{median(survey):.2f}'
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
    parser.add_argument('--accounting', type=Path, help='Physical and collected frame counts per reference run')
    parser.add_argument('--stalled', type=Path, help='Runs with a stalled generator CPU, from audit_generator_cpus.py --list')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    if args.references:
        capture(args.references, args.points)
        if args.accounting:
            collector(args.references, args.accounting)
    emit(args.points, args.out, args.accounting, args.stalled)
