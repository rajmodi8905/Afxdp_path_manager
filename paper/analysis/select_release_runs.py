#!/usr/bin/env python3
"""Export the release's compact per-run excerpt from the pinned evidence."""

import argparse
import csv
import hashlib
import json
from pathlib import Path


def read_json(path):
    return json.loads(path.read_bytes())


def selected(stage, result):
    group, measurement = result.split(' ', 1)
    parts = group.split('/')
    if stage == '01-loss-load':
        if parts[0] not in ('zero_copy_ipc_o2a', 'kni_physical_recirculation',
                            'flash_vanilla', 'combined_manager_native_only'):
            return False
        if measurement == 'PDR':
            return True
        if parts[-1] not in ('64', '1024'):
            return False
        anchors = {'zero_copy_ipc_o2a': '0.1', 'kni_physical_recirculation': '0.9'}
        return measurement == f'latency {anchors.get(parts[0], "0.5")}'
    if stage in ('02-chain-length', '04-matched-stock-kernel'):
        return parts[0] in ('native', 'onvm', 'mixed-o2a', 'stock-onvm') and measurement == 'PDR'
    if stage in ('e1-copy-crossing', 'e1z-zero-crossing'):
        return parts[-1] in ('64', '1024') and measurement == 'PDR'
    if stage in ('e2-xpm', 'e2-pmd-stock', 'e2-pmd-fixed'):
        return measurement == 'PDR'
    return stage == 'e1c' or stage.startswith('e3-spin-')


METRICS = ('frame_size', 'nf_count', 'repetition', 'offered_mpps', 'rx_mpps',
           'loss_pct', 'active_core_equivalents', 'cycles_per_packet',
           'cache_misses_per_packet', 'latency_p99_us')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('evidence', type=Path, help='archived results-paper directory')
    parser.add_argument('generated', type=Path, help='regenerated paper data and provenance')
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    r3 = args.evidence / 'paper-final-r3-20261212'
    followups = args.evidence / 'paper-followups-20261214'
    records = {}

    def add(path, expected_hash, result, repetition=None):
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != expected_hash:
            raise SystemExit(f'Archived record does not match its provenance: {path}')
        relative = path.relative_to(args.evidence).as_posix()
        point = json.loads(data)
        row = {field: point.get(field) for field in METRICS}
        if repetition is not None:
            row['repetition'] = repetition
        records.setdefault(relative, dict(record=relative, sha256=expected_hash, result=result, **row))

    for name in ('provenance.json', 'model-provenance.json', 'regression-provenance.json'):
        provenance = read_json(args.generated / name)
        for group in provenance['results'] if 'results' in provenance else provenance['records']:
            stage, result = group['stage'], group['result']
            if not group['records'] or (name == 'provenance.json' and not selected(stage, result)):
                continue
            root = (r3 if stage.startswith('0') else followups) / stage
            for evidence in group['records']:
                point = root / evidence['relative']
                if stage == 'e1c':
                    add(point / 'measurement-summary.json', evidence['sha256'], result,
                        repetition=int(point.name.rsplit('-r', 1)[1]))
                else:
                    add(point / 'point.json', evidence['sha256'], result)

    c1 = followups / 'c1-copy-attribution'
    published = Path(__file__).resolve().parents[1] / 'generated'
    c1_hashes = read_json(published / 'copy-provenance.json')['selected_point_sha256']
    for case in read_json(c1 / 'campaign-status.json')['cases'].values():
        for mode, group in case['groups'].items():
            result = f"C1 {mode} {case['event'] or 'throughput'} at {case['offered_pps']} pps"
            for relative in group:
                add(c1 / relative / 'point.json', c1_hashes[relative], result)

    with args.out.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, ('record', 'sha256', 'result', *METRICS), lineterminator='\n')
        writer.writeheader()
        writer.writerows(records[path] for path in sorted(records))
    print(f'Selected {len(records)} hash-verified per-run records')


if __name__ == '__main__':
    main()
