#!/usr/bin/env python3
"""Independently audit the selected matched subset; keep missing systems explicit."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

from matched_baselines import (expected_executables, parse_env, related_files, validate_executables,
                               validate_point_resources, verify_related)
from matched_baseline_audit import audit_records as baseline_audit
from matched_plan import VARIANTS, all_plans
from report_chains import plot, summaries
from report_ndrpdr import offline_analysis, require
import ndrpdr as ndr

ROOT = Path(__file__).resolve().parents[2]


def audit_point(base, record, plan, manifest):
    output = base / record['relative']
    evidence = record.get('related_evidence_sha256')
    verify_related(output, evidence)
    require(related_files(output, plan) == evidence, 'Matched evidence set differs')
    protocol = manifest['protocol']
    root = Path(protocol['implementation_root'])
    baseline = Path(protocol['baseline_root'])
    expected = expected_executables(plan, base / 'inputs', root, baseline)
    metadata = json.loads((output / 'metadata.json').read_text())
    validate_executables(metadata, expected, manifest['sha256'], protocol['git_sha'])
    validate_point_resources(output, plan, parse_env(base / 'inputs/matched.env'))
    raw = output / 'raw'
    records = []
    for line in (raw / 'manager.log').read_text(errors='replace').splitlines():
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            records.append(item)
    generator = json.loads((output / 'generator/result.json').read_text())
    point = json.loads((output / record['evidence_file']).read_text())
    require(generator['received_packets'] == point['received_packets']
            and generator['offered_packets'] == point['offered_packets'], 'Matched generator accounting differs')
    delivered = generator['received_packets'] + generator['warmup_received_packets']
    if plan['kind'] in ('stock-onvm', 'onvm-af-xdp'):
        errors, _ = baseline_audit(records, raw, plan['length'], delivered, plan['kind'] == 'onvm-af-xdp')
    else:
        sys.path.insert(0, str(ROOT / 'bench/zerocopy'))
        from audit import audit_records
        errors, _ = audit_records(records, plan['variant'], delivered,
                                  max(1, plan['native_nfs']), max(1, plan['onvm_nfs']))
        if plan['kind'] == 'native':
            sys.path.insert(0, str(ROOT / 'bench/paper'))
            from measure_point import audit_native_stages
            native_errors, _ = audit_native_stages(records, plan['length'], delivered)
            errors += native_errors
    require(not errors, 'Matched independent NF/socket audit failed: ' + str(errors))


def validated_protocol(base):
    manifest = json.loads((base / 'acquisition-manifest.json').read_text())
    protocol = manifest['protocol']
    require(protocol['experiment'] == '4-stock-kernel-subset' and protocol['plans'] == all_plans(),
            'Matched protocol/plan differs')
    require(protocol['planned_cases'] == 32 and protocol['frame_sizes_including_fcs'] == [64, 1024],
            'Matched matrix differs')
    require(protocol['review_item_4_complete'] is False and set(protocol['excluded_components']) == {'real-FLASH', 'AF_XDP-US'},
            'Missing baseline limitations must remain explicit')
    return manifest, protocol


def validated_qualifications(base):
    manifest, protocol = validated_protocol(base)
    state = json.loads((base / 'campaign-status.json').read_text())
    expected = {(p['kind'], p['length'], size) for p in all_plans() if p['length'] in (1, 4) for size in (64, 1024)}
    observed = set()
    for record in state['points']:
        identity = record['identity']
        if identity[6] != 'qualification':
            continue
        kind, length, variant, size, rate, duration, phase, repetition = identity
        key = (kind, length, size)
        require(key in expected and key not in observed and rate == 100000 and duration == 5 and repetition == 1,
                'Matched endpoint qualification identity differs')
        plan = next(p for p in all_plans() if (p['kind'], p['length']) == (kind, length))
        path = base / record['relative'] / record['evidence_file']
        require(ndr.digest(path) == record['evidence_sha256'], 'Qualification evidence digest differs')
        point = json.loads(path.read_text())
        require(record['classification'] == 'valid' and record['returncode'] == 0 and ndr.loss_pass(point, 0),
                'Matched endpoint qualification did not pass')
        require(point['nf_count'] == length and point['variant'] == variant == plan['variant']
                and point['frame_size'] == size and point['duration_seconds'] == 5,
                'Matched qualification workload differs')
        audit_point(base, record, plan, manifest)
        observed.add(key)
    require(observed == expected, 'Matched endpoint qualifications are incomplete')
    return {'acquisition_status': state['status'], 'qualified_points': len(observed),
            'review_item_4_complete': False, 'excluded_components': protocol['excluded_components']}


def validated_summaries(base):
    manifest, protocol = validated_protocol(base)
    validated_qualifications(base)
    state, rows = summaries(base, all_plans())
    expected_cases = {f"{p['kind']}/{p['length']}/{size}" for p in all_plans() for size in (64, 1024)}
    require(set(state['cases']) <= expected_cases, 'Unexpected matched frame size or case')
    if state['status'] == 'complete':
        require(set(state['cases']) == expected_cases, 'Completed matched subset does not contain all 32 cases')
    records = {record['relative']: record for record in state['points']}
    for case in state['cases'].values():
        if case['pdr']['rate_pps'] is None:
            continue
        for relative in case['pdr']['records'] + case['latency']:
            audit_point(base, records[relative], case['plan'], manifest)
    return state, rows, protocol


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    parser.add_argument('--plots', action='store_true')
    parser.add_argument('--hardware-lock', type=Path)
    parser.add_argument('--qualifications-only', action='store_true')
    args = parser.parse_args()
    with offline_analysis(args.plots, args.hardware_lock):
        base = args.base.resolve()
        if args.qualifications_only:
            require(not args.plots, 'Qualification audit does not generate plots')
            result = validated_qualifications(base)
            output = base / 'analysis'
            output.mkdir(exist_ok=True)
            (output / 'qualification-status.json').write_text(json.dumps(result, indent=2) + '\n')
            print(json.dumps(result))
            return
        state, rows, protocol = validated_summaries(base)
        output = base / 'analysis'
        output.mkdir(exist_ok=True)
        if rows:
            with (output / 'summary.csv').open('w') as stream:
                writer = csv.DictWriter(stream, fieldnames=list(dict.fromkeys(k for row in rows for k in row)))
                writer.writeheader()
                writer.writerows(rows)
        figures = []
        if args.plots:
            require(state['status'] in ('complete', 'stopped'), 'Matched acquisition is not at a clean boundary')
            figures = plot(rows, output, tuple(VARIANTS), 'matched',
                           'Matched stock-kernel subset; eight NIC-local DUT CPUs, one RX/TX queue\n'
                           'Five independent runs, median and 95% intervals; native1 integrates RX/NF/TX')
        result = {'acquisition_status': state['status'], 'completed_cases': len(state['cases']),
                  'planned_subset_cases': 32, 'summary_rows': len(rows), 'figures': figures,
                  'pdr_not_demonstrated': [key for key, case in state['cases'].items() if case['pdr']['rate_pps'] is None],
                  'source_limited_cases': [key for key, case in state['cases'].items() if case['pdr']['survey']['source_limited']],
                  'review_item_4_complete': False, 'excluded_components': protocol['excluded_components'],
                  'raw_nf_socket_execution_audits': 'replayed for every selected point',
                  'ci_scope': 'Approximate 95% bootstrap intervals of run medians; not true PDR capacity',
                  'latency_scope': 'Delivered-packet RTT at 50% of PDR; loss retained',
                  'analysis_source_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
        (output / 'report-status.json').write_text(json.dumps(result, indent=2) + '\n')
        print(json.dumps(result))


if __name__ == '__main__':
    main()
