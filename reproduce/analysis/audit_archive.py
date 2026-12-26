#!/usr/bin/env python3
"""Independently recompute published groups from the pinned per-run archive."""

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
from statistics import median


ROOT = Path(__file__).resolve().parents[2]
MAIN = 'paper-final-r3-20261212'
FOLLOWUP = 'paper-followups-20261214'
METRICS = ('offered_mpps', 'rx_mpps', 'loss_pct', 'active_core_equivalents',
           'cycles_per_packet', 'cache_misses_per_packet', 'latency_p50_us',
           'latency_p99_us')


def verified_bytes(path, expected=None):
    data = path.read_bytes()
    if expected is not None and hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f'{path}: SHA-256 mismatch')
    return data


def load(path, expected=None):
    return json.loads(verified_bytes(path, expected))


def measurement(archive, group, ref):
    stage = group['stage']
    root = archive / (MAIN if stage[:2].isdigit() else FOLLOWUP)
    name = 'measurement-summary.json' if stage == 'e1c' else 'point.json'
    path = root / stage / ref['relative'] / name
    point = load(path, ref['sha256'])
    sent, received, seconds = (point[key] for key in
                               ('offered_packets', 'received_packets', 'duration_seconds'))
    if not (0 <= received <= sent and sent > 0 and seconds == 30):
        raise ValueError(f'{path}: invalid confirmation counts or duration')
    if not all(point.get(key) is True for key in ('correctness_pass', 'generator_rate_pass')):
        raise ValueError(f'{path}: correctness or generator audit failed')
    if stage != 'e1c' and point.get('cleanup_verified') is not True:
        raise ValueError(f'{path}: absent cleanup verification')
    observed = (sent / seconds / 1e6, received / seconds / 1e6, (sent - received) / sent * 100)
    for key, value in zip(METRICS[:3], observed):
        if not math.isclose(point[key], value, rel_tol=1e-10, abs_tol=1e-12):
            raise ValueError(f'{path}: {key} disagrees with packet counts')
        point[key] = value
    if group['result'].endswith(' PDR') and ((sent - received) * 1000 > sent):
        raise ValueError(f'{path}: loss exceeds PDR limit')
    if stage == 'e1c':
        point['repetition'] = int(path.parent.name.rsplit('-r', 1)[1])
    return path.relative_to(archive).as_posix(), point


def independent_groups(archive, generated):
    for filename, key in (('provenance.json', 'results'), ('model-provenance.json', 'records')):
        for group in load(generated / filename)[key]:
            if not group['records']:
                continue
            if group['stage'] == 'e5-real-nfs-r2':
                ref, = group['records']
                summary = load(archive / FOLLOWUP / group['stage'] / ref['relative'], ref['sha256'])
                if not summary['passed'] or summary['expected_delivered'] != 750:
                    raise ValueError('Real-NF oracle did not verify the expected fixture')
                continue
            pairs = [measurement(archive, group, ref) for ref in group['records']]
            points = [point for _, point in pairs]
            if sorted(point['repetition'] for point in points) != list(range(1, 6)):
                raise ValueError(f'{group["stage"]}/{group["result"]}: expected five distinct trials')
            frame_sizes = {point['frame_size'] for point in points}
            if len(frame_sizes) != 1:
                raise ValueError(f'{group["result"]}: inconsistent FCS-inclusive sizes')
            yield {'stage': group['stage'], 'result': group['result'], 'frame_size': frame_sizes.pop(),
                   'n': len(points), 'rate_pps': group.get('rate_pps'),
                   **{metric: median(point[metric] for point in points) for metric in METRICS},
                   'max_loss_pct': max(point['loss_pct'] for point in points),
                   'min_rx_mpps': min(point['rx_mpps'] for point in points),
                   'max_rx_mpps': max(point['rx_mpps'] for point in points),
                   'records': '|'.join(path for path, _ in pairs)}


def paired_crossing(archive, generated):
    common = {}
    for group in load(generated / 'provenance.json')['results']:
        if group['stage'] != 'e1c' or not group['records']:
            continue
        variant, size = group['result'].split()[-1].split('/')
        samples = [measurement(archive, group, ref)[1] for ref in group['records']]
        common[variant, size] = {sample['repetition']: sample for sample in samples}
    for size in ('64', '1024'):
        copy, transfer = (common[variant, size] for variant in ('copy', 'zero'))
        if set(copy) != set(transfer) or len(copy) != 5:
            raise ValueError(f'Unmatched common-load repetitions for {size} B')
        for metric in METRICS[4:]:
            changes = []
            for rep in sorted(copy):
                if copy[rep]['offered_mpps'] != transfer[rep]['offered_mpps']:
                    raise ValueError(f'Unequal common load for {size} B repetition {rep}')
                changes.append(100 * (transfer[rep][metric] / copy[rep][metric] - 1))
            yield dict(frame_size_fcs_bytes=size, metric=metric, pairs=len(changes),
                       paired_change_pct_median=median(changes),
                       paired_change_pct_min=min(changes), paired_change_pct_max=max(changes))


def write_csv(path, rows):
    with path.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def attempt_census(archive):
    for file in sorted(archive.glob('**/campaign-status.json')):
        campaign = load(file)
        points = campaign.get('points', [])
        if not isinstance(points, list) or not points:
            continue
        categories = {}
        for point in points:
            classification = point.get('classification', 'unclassified')
            categories[classification] = categories.get(classification, 0) + 1
            if {'relative', 'evidence_file', 'evidence_sha256'} <= point.keys():
                path = file.parent / point['relative'] / point['evidence_file']
                verified_bytes(path, point['evidence_sha256'])
        yield {'stage': file.parent.relative_to(archive).as_posix(),
               'attempts': len(points), 'classifications': categories}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path, help='pinned results-paper directory')
    parser.add_argument('output', type=Path, help='fresh output directory')
    options = parser.parse_args()
    rows = list(independent_groups(options.archive, ROOT / 'paper/generated'))
    census = list(attempt_census(options.archive))
    options.output.mkdir(parents=True, exist_ok=False)
    write_csv(options.output / 'groups.csv', rows)
    write_csv(options.output / 'paired-crossing.csv',
              list(paired_crossing(options.archive, ROOT / 'paper/generated')))
    (options.output / 'attempts.json').write_text(json.dumps(census, indent=2) + '\n')
    print(f'Checked {len(rows)} groups, {sum(row["n"] for row in rows)} group-run references, '
          f'{sum(item["attempts"] for item in census)} attempt entries')


if __name__ == '__main__':
    main()
