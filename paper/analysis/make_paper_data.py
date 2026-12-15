#!/usr/bin/env python3
"""Build the paper's tables and figures from a campaign's raw point records.

Every number is recomputed from the per-run point.json files that each case
references. Throughput and latency are reported as the median of the five
independent confirmation/latency runs together with their minimum-maximum
range. For n = 5 independent runs, [min, max] contains the population median
with probability 1 - 2 * 0.5**5 = 93.75%; we label it as a range, never as a
95% interval.

Before a record is used, it is verified: its point.json must hash to the
evidence_sha256 the campaign recorded for it and be classified valid; every
group must hold five distinct, valid repetitions; confirmation runs must all be
within the PDR loss bound at the confirmed rate; and latency runs must sit at
their declared fraction of the PDR. Any failure stops the export. The export
also writes provenance.json, which ties every table row to its campaign stage,
case, placement and the hashes of the records it was computed from.

usage: make_paper_data.py CAMPAIGN_BASE OUTPUT_DIR [--copy-gains CSV]
"""
import argparse
import csv
import hashlib
import json
import re
import statistics
from pathlib import Path

PDR_LOSS_PCT = 0.1        # the PDR bound used by every search
RUNS = 5                  # independent confirmation / latency runs per result
RATE_TOLERANCE = 0.02     # a run's offered rate vs its declared target
PROVENANCE = []           # one entry per table row, written to provenance.json
_EVIDENCE = {}            # stage directory -> {relative: (sha256, classification)}

SYSTEMS = {  # loss/load variant -> paper label
    'combined_manager_native_only': 'Ours: native AF_XDP NFs',
    'combined_manager_onvm_only': 'Ours: unmodified ONVM NFs',
    'zero_copy_ipc_o2a': 'Ours: ONVM-to-native crossing (O2A)',
    'kni_physical_recirculation': 'KNI recirculation crossing',
    'upstream_open_netvm': 'Stock OpenNetVM (mlx5 PMD, kernel bypass)',
    'flash_vanilla': 'FLASH (AF_XDP)',
    'xdp_tx': 'XDP_TX in kernel (8 queues)',
    'dpdk_l2fwd': 'DPDK l2fwd (mlx5 PMD)',
}
MATCHED = {
    'native': 'Ours: native NFs', 'onvm': 'Ours: ONVM NFs',
    'stock-onvm': 'Stock OpenNetVM (mlx5 PMD)', 'onvm-af-xdp': 'Stock OpenNetVM (DPDK AF_XDP PMD)',
}
SHORT = {'combined_manager_native_only': 'native', 'combined_manager_onvm_only': 'onvm',
         'zero_copy_ipc_o2a': 'o2a', 'kni_physical_recirculation': 'kni',
         'upstream_open_netvm': 'stockonvm', 'flash_vanilla': 'flash', 'xdp_tx': 'xdptx',
         'dpdk_l2fwd': 'l2fwd'}
METRICS = ('rx_mpps', 'loss_pct', 'offered_mpps', 'active_core_equivalents',
           'cycles_per_packet', 'cache_misses_per_packet',
           'latency_p50_us', 'latency_p99_us', 'latency_p999_us')


def evidence(stage):
    """The campaign's own record of every point it measured in this stage."""
    if stage not in _EVIDENCE:
        state = json.loads((stage / 'campaign-status.json').read_text())
        _EVIDENCE[stage] = {p['relative']: (p.get('evidence_sha256'), p.get('classification'))
                            for p in state.get('points', [])}
    return _EVIDENCE[stage]


def load(stage, relatives, target_pps=None, max_loss_pct=None, what='group'):
    """Load and verify one group of runs; any failed check stops the export."""
    if len(relatives) != RUNS or len(set(relatives)) != RUNS:
        raise SystemExit(f'{stage.name}: {what}: expected {RUNS} distinct runs, got {relatives}')
    known = evidence(stage)
    records, hashes = [], []
    for relative in relatives:
        data = (stage / relative / 'point.json').read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        recorded, classification = known.get(relative, (None, None))
        if recorded != digest:
            raise SystemExit(f'{relative}: point.json does not match the campaign\'s evidence hash')
        if classification != 'valid':
            raise SystemExit(f'{relative}: classified {classification!r} by the campaign')
        point = json.loads(data)
        if not point.get('correctness_pass') or not point.get('cleanup_verified') or point.get('errors'):
            raise SystemExit(f'{relative}: point is not a valid measurement')
        if max_loss_pct is not None and point['loss_pct'] > max_loss_pct:
            raise SystemExit(f'{relative}: loss {point["loss_pct"]:.4f}% exceeds the {max_loss_pct}% bound')
        if target_pps is not None and abs(point['offered_mpps'] * 1e6 / target_pps - 1) > RATE_TOLERANCE:
            raise SystemExit(f'{relative}: offered {point["offered_mpps"]:.4f} Mpps, declared {target_pps / 1e6:.4f}')
        records.append(point)
        hashes.append(dict(relative=relative, sha256=digest))
    reps = [r.get('repetition') for r in records]
    if len(set(reps)) != RUNS:
        raise SystemExit(f'{stage.name}: {what}: repetitions are not distinct: {reps}')
    return records, hashes


def provenance(stage, what, hashes, **context):
    PROVENANCE.append(dict(stage=stage.name, result=what, records=hashes, **context))


def summary(records):
    row = {'runs': len(records)}
    for metric in METRICS:
        values = [r[metric] for r in records if isinstance(r.get(metric), (int, float))]
        if values:
            row[metric] = statistics.median(values)
            row[metric + '_min'] = min(values)
            row[metric + '_max'] = max(values)
    return row


def write_csv(path, rows):
    keys = []
    for row in rows:
        keys += [k for k in row if k not in keys]
    with path.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=keys)
        writer.writeheader()
        writer.writerows(rows)


PER_POINT_ENV = re.compile(r'(OUTPUT|RATE|PPS|DURATION|REPETITION|LABEL|PACKET_COUNT|SEED|LOAD|WARMUP|RESULT|POINT_DIR)')
# Each campaign runs from a hashed snapshot of its inputs inside its own results directory; the
# snapshot path names the campaign, so it is reduced to the file name (the hash still has to match).
SNAPSHOT = re.compile(r'^.*/bench/results/.*/inputs/')


def point_identity(point_dir):
    """(executables, generator sha, configuration, environment without per-point keys) of a point."""
    meta = json.loads((point_dir / 'metadata.json').read_text())
    env = {k: SNAPSHOT.sub('inputs/', v) if isinstance(v, str) else v
           for k, v in meta.get('environment_overrides', {}).items() if not PER_POINT_ENV.search(k)}
    copy = env.pop('BENCH_CROSSING_COPY', '0')
    executables = tuple(sorted((SNAPSHOT.sub('inputs/', x['path']), x['sha256'])
                               for x in meta['running_dut_executables']))
    return dict(executables=executables, generator=meta['generator_binary_sha256'],
                configuration=json.dumps(meta.get('configuration'), sort_keys=True),
                environment=json.dumps(env, sort_keys=True)), copy


def campaign_relatives(stage):
    state = json.loads((stage / 'campaign-status.json').read_text())
    selected = []
    for case in state['cases'].values():
        if case['pdr']['rate_pps'] is not None:
            selected += case['pdr']['records']
            for group in (case.get('latency') or {}).values() if isinstance(case.get('latency'), dict) else [case.get('latency') or []]:
                selected += group
    return selected


def same_build(copy_stage, zero_stage):
    """Refuse a same-build ratio unless E1 and E1z ran the same binaries, generator and settings."""
    manifests = [json.loads((s / 'acquisition-manifest.json').read_text()) for s in (copy_stage, zero_stage)]
    ignore = {'crossing_handoff', 'sizes_including_fcs'}
    protocols = [{k: v for k, v in m['protocol'].items() if k not in ignore} for m in manifests]
    if protocols[0] != protocols[1]:
        diff = sorted(k for k in set(protocols[0]) | set(protocols[1]) if protocols[0].get(k) != protocols[1].get(k))
        raise SystemExit(f'E1/E1z protocols differ in {diff}')
    # Each campaign snapshots its inputs into its own results directory, so those keys carry the
    # campaign's directory name; compare them by file name, everything else by full path.
    hashes = [{SNAPSHOT.sub('inputs/', k): v for k, v in m['sha256'].items()} for m in manifests]
    if hashes[0] != hashes[1]:
        diff = sorted(k for k in set(hashes[0]) | set(hashes[1]) if hashes[0].get(k) != hashes[1].get(k))
        raise SystemExit(f'E1/E1z input hashes differ: {diff[:5]}')
    identities = {}
    for stage, mode in ((copy_stage, '1'), (zero_stage, '0')):
        for relative in campaign_relatives(stage):
            identity, copy = point_identity(stage / relative)
            if copy != mode:
                raise SystemExit(f'{stage.name}/{relative}: BENCH_CROSSING_COPY={copy}, expected {mode}')
            identities.setdefault(json.dumps(identity, sort_keys=True), []).append(f'{stage.name}/{relative}')
    if len(identities) != 1:
        raise SystemExit('E1/E1z points differ in binaries, generator or settings: '
                         + '; '.join(v[0] for v in identities.values()))
    identity = json.loads(next(iter(identities)))
    PROVENANCE.append(dict(stage=f'{copy_stage.name}+{zero_stage.name}', result='same-build check',
                           records=[], executables=identity['executables'], generator_sha256=identity['generator'],
                           points_checked=sum(len(v) for v in identities.values())))


def same_epoch(stages):
    """Refuse a same-epoch matched comparison unless the campaigns share build, generator and config."""
    shared = ('bench_capacitygen', 'matched.env', 'onvm_mgr_combined', 'af_xdp_kern.o')
    seen = {}
    for stage in stages:
        manifest = json.loads((stage / 'acquisition-manifest.json').read_text())
        inputs = {Path(k).name: v for k, v in manifest['sha256'].items() if '/inputs/' in k}
        key = (manifest['protocol']['git_sha'], manifest['protocol']['implementation_root'],
               tuple(inputs.get(name) for name in shared))
        if None in key[2]:
            raise SystemExit(f'{stage}: manifest lacks one of {shared}')
        seen.setdefault(key, []).append(stage.name)
    if len(seen) != 1:
        raise SystemExit(f'matched follow-ups differ in build, generator or config: {list(seen.values())}')
    (git_sha, root, hashes), = seen
    PROVENANCE.append(dict(stage='+'.join(s.name for s in stages), result='same-epoch check', records=[],
                           git_sha=git_sha, implementation_root=root, input_sha256=dict(zip(shared, hashes))))


def common_load(stage):
    """Copy vs zero-copy O2A runs at one offered rate (E1 at a shared load): rows per mode and size."""
    series = list(csv.DictReader((stage / 'series.tsv').open(), delimiter='\t'))
    groups, identities, hashes, reps = {}, {}, {}, {}
    for run in series:
        point = stage / run['name']
        if run['rc'] != '0' or not (point / 'measurement-summary.json').is_file():
            raise SystemExit(f'{point}: run failed (rc {run["rc"]}); the common-load comparison needs every run')
        data = (point / 'measurement-summary.json').read_bytes()
        record = json.loads(data)
        identity, copy = point_identity(point)
        if copy != ('1' if run['mode'] == 'copy' else '0'):
            raise SystemExit(f'{point}: BENCH_CROSSING_COPY={copy} does not match mode {run["mode"]}')
        if not record.get('correctness_pass') or record.get('errors'):
            raise SystemExit(f'{point}: not a valid measurement')
        if abs(record['offered_mpps'] * 1e6 / float(run['offered_pps']) - 1) > RATE_TOLERANCE:
            raise SystemExit(f'{point}: offered {record["offered_mpps"]} Mpps, declared {run["offered_pps"]} pps')
        identities.setdefault(json.dumps(identity, sort_keys=True), []).append(run['name'])
        key = (run['mode'], int(run['frame_size']))
        reps.setdefault(key, set()).add(run['repetition'])  # smoke runs all record repetition 1
        groups.setdefault(key, []).append(record)
        hashes.setdefault(key, []).append(dict(relative=run['name'], sha256=hashlib.sha256(data).hexdigest()))
    if len(identities) != 1:
        raise SystemExit('common-load runs differ in binaries, generator or settings: '
                         + '; '.join(v[0] for v in identities.values()))
    rows = []
    for (mode, size), records in sorted(groups.items()):
        if len(records) != RUNS or len(reps[(mode, size)]) != RUNS:
            raise SystemExit(f'common load {mode}/{size}: expected {RUNS} runs, got {len(records)}')
        row = dict(mode=mode, frame_size=size, offered_mpps=statistics.median(r['offered_mpps'] for r in records))
        row.update(summary(records))
        rows.append(row)
        provenance(stage, f'common load {mode}/{size}', hashes[(mode, size)])
    identity = json.loads(next(iter(identities)))
    PROVENANCE.append(dict(stage=stage.name, result='common-load same-build check', records=[],
                           executables=identity['executables'], generator_sha256=identity['generator']))
    return rows


def loss_load(base, stage=None):
    stage = stage or base / '01-loss-load'
    state = json.loads((stage / 'campaign-status.json').read_text())
    pdr, latency = [], []
    for case in state['cases'].values():
        variant, size = case['variant'], case['frame_size']
        if case['pdr']['rate_pps'] is None:
            pdr.append(dict(variant=variant, system=SYSTEMS[variant], frame_size=size, pdr_demonstrated=False))
            continue
        rate = case['pdr']['rate_pps']
        row = dict(variant=variant, system=SYSTEMS[variant], frame_size=size, pdr_demonstrated=True,
                   pdr_offered_pps=rate)
        records, hashes = load(stage, case['pdr']['records'], rate, PDR_LOSS_PCT, f'{variant}/{size} PDR')
        row.update(summary(records))
        pdr.append(row)
        provenance(stage, f'{variant}/{size} PDR', hashes, rate_pps=rate)
        for fraction, relatives in sorted(case.get('latency', {}).items()):
            lat = dict(variant=variant, system=SYSTEMS[variant], frame_size=size,
                       load_fraction_of_pdr=float(fraction))
            records, hashes = load(stage, relatives, float(fraction) * rate, None,
                                   f'{variant}/{size} latency at {fraction} of PDR')
            lat.update(summary(records))
            latency.append(lat)
            provenance(stage, f'{variant}/{size} latency {fraction}', hashes, rate_pps=float(fraction) * rate)
    return pdr, latency


def staged(base, directory, labels):
    stage = base / directory
    state = json.loads((stage / 'campaign-status.json').read_text())
    pdr, latency = [], []
    for key, case in state['cases'].items():
        plan = case['plan']
        kind = plan['kind']
        common = dict(kind=kind, system=labels.get(kind, kind), nfs=plan['length'],
                      frame_size=case['frame_size'])
        if case['pdr']['rate_pps'] is None:
            pdr.append(dict(common, pdr_demonstrated=False))
            continue
        rate = case['pdr']['rate_pps']
        row = dict(common, pdr_demonstrated=True, pdr_offered_pps=rate)
        records, hashes = load(stage, case['pdr']['records'], rate, PDR_LOSS_PCT, f'{key} PDR')
        row.update(summary(records))
        pdr.append(row)
        provenance(stage, f'{key} PDR', hashes, rate_pps=rate, plan=plan)
        if case.get('latency'):
            fraction = case.get('latency_fraction_of_pdr', 0.5)
            lat = dict(common, load_fraction_of_pdr=fraction)
            records, hashes = load(stage, case['latency'], fraction * rate, None, f'{key} latency')
            lat.update(summary(records))
            latency.append(lat)
            provenance(stage, f'{key} latency {fraction}', hashes, rate_pps=fraction * rate, plan=plan)
    return pdr, latency


def survey_peaks(base, directory):
    """Highest delivered rate among each case's valid 5 s survey runs, with that run's loss.

    The PDR search records only its bracket, so we read the survey points themselves. This shows
    what a system forwards when it is allowed to lose more than 0.1%."""
    rows = []
    for case_dir in sorted((base / directory / 'points').glob('*/*/*')):
        kind, nfs, size = case_dir.parts[-3:]
        best = None
        for point_file in case_dir.glob('*survey*/point.json'):
            point = json.loads(point_file.read_text())
            if not point.get('correctness_pass') or not point.get('cleanup_verified') or point.get('errors'):
                continue
            if best is None or point['rx_mpps'] > best['rx_mpps']:
                best = point
        if best:
            rows.append(dict(kind=kind, nfs=int(nfs), frame_size=int(size), peak_rx_mpps=best['rx_mpps'],
                             peak_offered_mpps=best.get('offered_mpps'), peak_loss_pct=best.get('loss_pct')))
    return rows


def macros(out, tables):
    """generated/results.tex: one \\res{key} per number the paper quotes, from the same rows."""
    values = {}
    exact = {}  # unrounded value of every number put(), so no ratio is computed from a rounded macro
    raw = exact

    def put(key, value, digits=2):
        values[key] = f'{value:.{digits}f}'
        exact[key] = float(value)

    def counters(key, row):
        for metric, suffix, digits in (('active_core_equivalents', 'cores', 1),
                                       ('cycles_per_packet', 'cyc', 0),
                                       ('cache_misses_per_packet', 'llc', 1)):
            if isinstance(row.get(metric), (int, float)):
                put(f'{key}-{suffix}', row[metric], digits)

    for row in tables.get('loss_load_pdr', []):
        if row.get('pdr_demonstrated'):
            key = f"ll-{SHORT[row['variant']]}-{row['frame_size']}"
            put(key, row['rx_mpps'])
            counters(key, row)
    for row in tables.get('loss_load_latency', []):
        pct = round(row['load_fraction_of_pdr'] * 100)
        key = f"ll-{SHORT[row['variant']]}-{row['frame_size']}-lat{pct}"
        put(key + '-rate', row['rx_mpps'], 3 if row['rx_mpps'] < 1 else 2)
        counters(key, row)
        if isinstance(row.get('loss_pct_max'), (int, float)):
            put(key + '-lossmax', row['loss_pct_max'], 3)
        for q in ('p50', 'p99'):
            if f'latency_{q}_us' in row:
                put(f"{key}-{q}", row[f'latency_{q}_us'], 1)
    for size in (64, 128, 512, 1024):
        if f'll-o2a-{size}' in values:
            values[f'o2a-pdr-{size}'] = values[f'll-o2a-{size}']
            if f'll-kni-{size}' in values:
                put(f'o2a-vs-kni-{size}', exact[f'll-o2a-{size}'] / exact[f'll-kni-{size}'], 1)
                if exact.get(f'll-o2a-{size}-cores') and exact.get(f'll-kni-{size}-cores'):
                    put(f'o2a-vs-kni-per-core-{size}',
                        (exact[f'll-o2a-{size}'] / exact[f'll-o2a-{size}-cores']) /
                        (exact[f'll-kni-{size}'] / exact[f'll-kni-{size}-cores']), 1)
                ours, kni = raw.get(f'll-o2a-{size}-lat10-cyc'), raw.get(f'll-kni-{size}-lat90-cyc')
                if ours and kni:  # common load: XPM polls, so it spends more cycles per packet at light load
                    put(f'o2a-vs-kni-common-cyc-pct-{size}', 100.0 * (ours / kni - 1), 0)
                ours, kni = raw.get(f'll-o2a-{size}-lat10-llc'), raw.get(f'll-kni-{size}-lat90-llc')
                if ours and kni:
                    put(f'o2a-vs-kni-common-llc-pct-{size}', 100.0 * (1 - ours / kni), 0)
                for q in ('p50', 'p99'):  # common load: ours at 10% of its PDR, KNI at 90% of its own
                    ours, kni = exact.get(f'll-o2a-{size}-lat10-{q}'), exact.get(f'll-kni-{size}-lat90-{q}')
                    if ours and kni:
                        put(f'kni-vs-o2a-common-{q}-{size}', float(kni) / float(ours), 0)
            for q in ('p50', 'p99'):
                if f'll-o2a-{size}-lat50-{q}' in values:
                    values[f'o2a-lat50-{q}-{size}'] = values[f'll-o2a-{size}-lat50-{q}']
    for size in (64, 128, 512, 1024):
        flash = exact.get(f'll-flash-{size}')
        if not flash:
            continue
        if exact.get(f'll-native-{size}'):  # two native NFs vs FLASH's one NF, same stage
            values[f'll-native-vs-flash-{size}'] = f"{exact[f'll-native-{size}'] / float(flash):.2f}"
        for at in ('', '-lat50'):  # cycles per delivered packet, two-NF XPM over one-NF FLASH
            ours, theirs = raw.get(f'll-native-{size}{at}-cyc'), raw.get(f'll-flash-{size}{at}-cyc')
            if ours and theirs:
                put(f'native-vs-flash-cyc{at}-{size}', ours / theirs, 2)
    for row in tables.get('copy_crossing_pdr', []):  # control E1: O2A with a copying crossing
        if row.get('pdr_demonstrated'):
            size = row['frame_size']
            put(f'cc-o2a-{size}', row['rx_mpps'])
            if 'active_core_equivalents' in row:
                put(f'cc-o2a-{size}-cores', row['active_core_equivalents'], 1)
            if exact.get(f'll-o2a-{size}'):  # the text adds the times sign
                put(f'o2a-vs-copy-{size}',
                    exact[f'll-o2a-{size}'] / exact[f'cc-o2a-{size}'], 2)
    for row in tables.get('zero_crossing_pdr', []):  # E1z: zero-copy O2A on the E1 build, same campaign settings
        if row.get('pdr_demonstrated'):
            size = row['frame_size']
            put(f'zc-o2a-{size}', row['rx_mpps'])
            if exact.get(f'cc-o2a-{size}'):
                put(f'o2a-vs-copy-same-build-{size}', float(row['rx_mpps']) / exact[f'cc-o2a-{size}'], 2)
                put(f'copy-vs-zc-same-build-pct-{size}', 100.0 * (exact[f'cc-o2a-{size}'] / float(row['rx_mpps']) - 1), 1)
            if exact.get(f'll-o2a-{size}'):
                put(f'zc-o2a-vs-r3-{size}', 100.0 * (float(row['rx_mpps']) / exact[f'll-o2a-{size}'] - 1), 1)
    for row in tables.get('pmd_fixed_pdr', []):  # E2: stock ONVM over the AF_XDP PMD with the TX fix
        if row.get('pdr_demonstrated'):
            key = f"e2-{row['kind']}-{row['nfs']}-{row['frame_size']}"
            put(key, row['rx_mpps'])
            put(key + '-cores', row['active_core_equivalents'], 1)
    for prefix, table in (('fu-xpm', 'xpm_matched_pdr'), ('fu-fixed', 'pmd_fixed_pdr'), ('fu-old', 'pmd_stock_pdr')):
        if not (tables.get('xpm_matched_pdr') and tables.get(table)):
            continue  # same-epoch values only when XPM was re-measured with the PMDs
        for row in tables[table]:
            if row.get('pdr_demonstrated'):
                key = f"{prefix}-{row['kind']}-{row['nfs']}-{row['frame_size']}"
                put(key, row['rx_mpps'])
                counters(key, row)
    for size in (64, 1024):
        for pmd in ('fixed', 'old'):
            pairs = [(n, exact[f'fu-xpm-onvm-{n}-{size}'], exact[f'fu-{pmd}-onvm-af-xdp-{n}-{size}'])
                     for n in (1, 2, 3, 4)
                     if exact.get(f'fu-xpm-onvm-{n}-{size}') and exact.get(f'fu-{pmd}-onvm-af-xdp-{n}-{size}')]
            for n, ours, base in pairs:
                put(f'fu-onvm-vs-{pmd}-{n}-{size}', ours / base)
            if pairs:
                put(f'fu-onvm-vs-{pmd}-min-{size}', min(a / b for _, a, b in pairs))
                put(f'fu-onvm-vs-{pmd}-max-{size}', max(a / b for _, a, b in pairs))
            for suffix in ('llc', 'cyc', 'cores'):  # per delivered packet (cores: absolute), at each PDR
                change = [100.0 * (exact[f'fu-xpm-onvm-{n}-{size}-{suffix}']
                                   / exact[f'fu-{pmd}-onvm-af-xdp-{n}-{size}-{suffix}'] - 1)
                          for n, _, _ in pairs
                          if exact.get(f'fu-xpm-onvm-{n}-{size}-{suffix}')
                          and exact.get(f'fu-{pmd}-onvm-af-xdp-{n}-{size}-{suffix}')]
                if change:  # absolute values for prose: "52-57% fewer"
                    put(f'fu-onvm-vs-{pmd}-{suffix}-absmin-{size}', min(abs(c) for c in change), 0)
                    put(f'fu-onvm-vs-{pmd}-{suffix}-absmax-{size}', max(abs(c) for c in change), 0)
            rates = [exact[f'fu-{pmd}-onvm-af-xdp-{n}-{size}'] for n in (1, 2, 3, 4)
                     if exact.get(f'fu-{pmd}-onvm-af-xdp-{n}-{size}')]
            if rates:
                put(f'fu-{pmd}-min-{size}', min(rates))
                put(f'fu-{pmd}-max-{size}', max(rates))
        gain = [exact[f'fu-fixed-onvm-af-xdp-{n}-{size}'] / exact[f'fu-old-onvm-af-xdp-{n}-{size}']
                for n in (1, 2, 3, 4)
                if exact.get(f'fu-fixed-onvm-af-xdp-{n}-{size}') and exact.get(f'fu-old-onvm-af-xdp-{n}-{size}')]
        if gain:
            put(f'fu-fix-gain-min-{size}', min(gain))
            put(f'fu-fix-gain-max-{size}', max(gain))
    for row in tables.get('copy_common', []):  # E1 at a shared load: same build, only the hand-off differs
        key = f"cl-{row['mode']}-{row['frame_size']}"
        put(key + '-offered', row['offered_mpps'])
        put(key + '-rx', row['rx_mpps'])
        put(key + '-lossmax', row['loss_pct_max'], 3)
        counters(key, row)
        for q in ('p50', 'p99'):
            put(f'{key}-{q}', row[f'latency_{q}_us'], 1)
    for size in (64, 1024):
        z, c = f'cl-zero-{size}', f'cl-copy-{size}'
        for suffix in ('cyc', 'llc', 'p99', 'p50', 'cores'):
            if exact.get(f'{z}-{suffix}') and exact.get(f'{c}-{suffix}'):
                put(f'cl-change-{suffix}-{size}', 100.0 * (exact[f'{z}-{suffix}'] / exact[f'{c}-{suffix}'] - 1), 1)
    for row in tables.get('e5', []):  # E5: real upstream ONVM NFs ahead of the O2A crossing
        for key in ('sent', 'flows', 'blocked_flows', 'expected_delivered', 'expected_dropped', 'valid'):
            put(f'e5-{key.replace("_", "-")}', row[key], 0)
    for row in tables.get('copy_crossing_latency', []):
        pct = round(row['load_fraction_of_pdr'] * 100)
        key = f"cc-o2a-{row['frame_size']}-lat{pct}"
        put(key + '-rate', row['rx_mpps'], 3 if row['rx_mpps'] < 1 else 2)
        for q in ('p50', 'p99'):
            if f'latency_{q}_us' in row:
                put(f'{key}-{q}', row[f'latency_{q}_us'], 1)
    gaps = [100.0 * (1 - exact[f'll-native-{s}'] / exact[f'll-flash-{s}'])
            for s in (64, 128, 512, 1024) if exact.get(f'll-native-{s}') and exact.get(f'll-flash-{s}')]
    if gaps:
        put('ll-native-vs-flash-gap-min', min(gaps), 0)
        put('ll-native-vs-flash-gap-max', max(gaps), 0)
    for table, prefix in (('matched_pdr', 'matched'), ('chains_pdr', 'chains')):
        for row in tables.get(table, []):
            if row.get('pdr_demonstrated'):
                key = f"{prefix}-{row['kind']}-{row['nfs']}-{row['frame_size']}"
                put(key, row['rx_mpps'])
                counters(key, row)
    for table, prefix in (('matched_latency', 'matched'), ('chains_latency', 'chains')):
        for row in tables.get(table, []):
            pct = round(row['load_fraction_of_pdr'] * 100)
            for q in ('p50', 'p99'):
                if f'latency_{q}_us' in row:
                    put(f"{prefix}-{row['kind']}-{row['nfs']}-{row['frame_size']}-lat{pct}-{q}",
                        row[f'latency_{q}_us'], 1)
    for key in [k for k in list(exact) if k.startswith('matched-onvm-af-xdp-')]:
        tail = key[len('matched-onvm-af-xdp-'):]
        for kind in ('onvm', 'native'):
            ours = exact.get(f'matched-{kind}-{tail}')
            if ours:
                values[f'matched-{kind}-vs-afxdp-{tail}'] = f'{float(ours) / exact[key]:.2f}$\\times$'
        stock = exact.get(f'matched-stock-onvm-{tail}')
        if stock and exact.get(f'matched-onvm-{tail}'):
            values[f'matched-onvm-vs-stock-{tail}'] = f"{exact[f'matched-onvm-{tail}'] / float(stock):.2f}$\\times$"
    for size in (64, 128, 512, 1024):  # latency of the KNI crossing relative to ours, at 50% of each PDR
        for q in ('p50', 'p99'):
            ours, kni = exact.get(f'll-o2a-{size}-lat50-{q}'), exact.get(f'll-kni-{size}-lat50-{q}')
            if ours and kni:
                put(f'kni-vs-o2a-lat50-{q}-{size}', float(kni) / float(ours), 1)
    for size in (64, 1024):  # ONVM on our manager vs stock ONVM over the AF_XDP PMD, across chain lengths
        ratios = [exact[f'matched-onvm-{n}-{size}'] / exact[f'matched-onvm-af-xdp-{n}-{size}']
                  for n in (1, 2, 3, 4)
                  if exact.get(f'matched-onvm-{n}-{size}') and exact.get(f'matched-onvm-af-xdp-{n}-{size}')]
        if ratios:
            put(f'matched-onvm-vs-afxdp-min-{size}', min(ratios))
            put(f'matched-onvm-vs-afxdp-max-{size}', max(ratios))
        for kind in ('native', 'onvm', 'mixed-o2a'):  # shortest chain of each kind (mixed starts at 2)
            lengths = sorted(r['nfs'] for r in tables.get('chains_pdr', [])
                             if r['kind'] == kind and r['frame_size'] == size and r.get('pdr_demonstrated'))
            if lengths and lengths[-1] == 4 and lengths[0] < 4:
                shortest, four = values[f'chains-{kind}-{lengths[0]}-{size}'], values[f'chains-{kind}-4-{size}']
                put(f'chains-{kind}-drop-{size}', 100.0 * (1 - float(four) / float(shortest)), 0)
        for kind in ('native', 'onvm'):  # chain scaling on the eight NIC-local CPUs (matched stage)
            one, four = exact.get(f'matched-{kind}-1-{size}'), exact.get(f'matched-{kind}-4-{size}')
            if one and four:
                put(f'scale-{kind}-drop-{size}', 100.0 * (1 - float(four) / float(one)), 0)
        gaps = [100.0 * (exact[f'chains-mixed-o2a-{n}-{size}'] / exact[f'chains-native-{n}-{size}'] - 1)
                for n in (2, 3, 4)
                if exact.get(f'chains-mixed-o2a-{n}-{size}') and exact.get(f'chains-native-{n}-{size}')]
        if gaps:  # mixed chain against a native chain of the same length, same two-node layout
            put(f'chains-mixed-vs-native-min-{size}', min(gaps), 0)
            put(f'chains-mixed-vs-native-max-{size}', max(gaps), 0)
    penalty = [100.0 * (1 - exact[f'chains-{k}-{n}-{s}'] / exact[f'matched-{k}-{n}-{s}'])
               for k in ('native', 'onvm') for n in (1, 2, 3, 4) for s in (64, 1024)
               if exact.get(f'chains-{k}-{n}-{s}') and exact.get(f'matched-{k}-{n}-{s}')]
    if penalty:  # NF workers on the remote NUMA node (chain stage) against NIC-local (matched stage)
        put('chains-placement-penalty-min', min(penalty), 0)
        put('chains-placement-penalty-max', max(penalty), 0)
    for size in (64, 1024):
        fixed = [(n, exact[f'e2-onvm-af-xdp-{n}-{size}']) for n in (1, 2, 3, 4)
                 if exact.get(f'e2-onvm-af-xdp-{n}-{size}')]
        if fixed:
            gain = [v / exact[f'matched-onvm-af-xdp-{n}-{size}'] for n, v in fixed
                    if exact.get(f'matched-onvm-af-xdp-{n}-{size}')]
            ours = [exact[f'matched-onvm-{n}-{size}'] / v for n, v in fixed
                    if exact.get(f'matched-onvm-{n}-{size}')]
            if gain:
                put(f'e2-fix-gain-min-{size}', min(gain))
                put(f'e2-fix-gain-max-{size}', max(gain))
            if ours:
                put(f'matched-onvm-vs-fixed-min-{size}', min(ours))
                put(f'matched-onvm-vs-fixed-max-{size}', max(ours))
    for row in tables.get('matched_survey_peaks', []):
        key = f"matched-{row['kind']}-{row['nfs']}-{row['frame_size']}"
        put(key + '-peak', row['peak_rx_mpps'])
        put(key + '-peakloss', row['peak_loss_pct'], 2)
    lines = ['% Generated by paper/analysis/make_paper_data.py; do not edit.']
    lines += [f'\\expandafter\\def\\csname res@{k}\\endcsname{{{v}}}' for k, v in sorted(values.items())]
    (out / 'results.tex').write_text('\n'.join(lines) + '\n')
    return len(values)


def figures(out, tables):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    plt.rcParams.update({'font.size': 8, 'figure.dpi': 200, 'savefig.bbox': 'tight',
                         'axes.spines.top': False, 'axes.spines.right': False})
    marks = 'osD^vP*X'

    def errorbars(ax, rows, x, label, marker, ls='-', color=None):
        rows = sorted(rows, key=lambda r: r[x])
        xs = [r[x] for r in rows]
        ys = [r['rx_mpps'] for r in rows]
        lo = [r['rx_mpps'] - r['rx_mpps_min'] for r in rows]
        hi = [r['rx_mpps_max'] - r['rx_mpps'] for r in rows]
        ax.errorbar(xs, ys, yerr=[lo, hi], marker=marker, ms=3.5, lw=1.2, capsize=2, label=label, ls=ls,
                    color=color)

    def save(fig, name):
        fig.savefig(out / name)
        plt.close(fig)
        (out / (name + '.expected')).unlink(missing_ok=True)  # measured figure replaces a placeholder

    def size_axis(ax):
        ax.set_xscale('log', base=2)
        ax.set_xticks([64, 128, 512, 1024], ['64', '128', '512', '1024'])
        ax.set_xlabel('Frame size (bytes, incl. FCS)')

    ll = [r for r in tables.get('loss_load_pdr', []) if r.get('pdr_demonstrated')]
    matched = [r for r in tables.get('matched_pdr', []) if r.get('pdr_demonstrated')]

    # (1) native chain vs vanilla FLASH, PDR by frame size.
    series = [('Ours: native, 2 NFs', [r for r in ll if r['variant'] == 'combined_manager_native_only']),
              ('FLASH (vanilla), 1 NF', [r for r in ll if r['variant'] == 'flash_vanilla'])]
    if any(rows for _, rows in series):
        fig, ax = plt.subplots(figsize=(3.4, 2.2))
        for i, (label, rows) in enumerate(series):
            if rows:
                errorbars(ax, rows, 'frame_size', label, marks[i])
        size_axis(ax)
        ax.set_ylabel('PDR throughput (Mpps)')
        ax.set_ylim(bottom=0)
        ax.legend(fontsize=6, frameon=False)
        save(fig, 'fig-native-flash.pdf')

    # (2) ONVM NFs on our manager vs stock OpenNetVM on the same AF_XDP path, by chain length. With the
    # follow-up campaigns, plot the same-session set: ours, stock with the PMD's TX routine fixed, and stock
    # with the PMD as shipped (one build, generator and host setup); otherwise the main campaign's set.
    kinds = ('onvm', 'onvm-af-xdp', 'native')
    rows = [r for r in matched if r['kind'] in kinds]
    session = [('Ours: ONVM NFs', 'xpm_matched_pdr', 'onvm'),
               ('Stock OpenNetVM, AF_XDP PMD with TX fix', 'pmd_fixed_pdr', 'onvm-af-xdp'),
               ('Stock OpenNetVM, AF_XDP PMD as shipped', 'pmd_stock_pdr', 'onvm-af-xdp')]
    if all(tables.get(name) for _, name, _ in session):
        sizes = sorted({r['frame_size'] for r in tables['xpm_matched_pdr']})
        fig, axes = plt.subplots(1, len(sizes), figsize=(3.4 if len(sizes) == 1 else 6.8, 2.2), sharey=True)
        axes = axes if len(sizes) > 1 else [axes]
        for ax, size in zip(axes, sizes):
            for i, (label, name, kind) in enumerate(session):
                selected = [r for r in tables[name] if r.get('pdr_demonstrated') and r['kind'] == kind
                            and r['frame_size'] == size]
                if selected:
                    errorbars(ax, selected, 'nfs', label, marks[i], ls='--' if i == 2 else '-',
                              color=('C0', 'C1', '0.45')[i])
            ax.set_title(f'{size}-byte frames')
            ax.set_xlabel('NFs in chain')
            ax.set_xticks([1, 2, 3, 4])
            ax.set_ylim(bottom=0)
        axes[0].set_ylabel('PDR throughput (Mpps)')
        axes[-1].legend(fontsize=6, frameon=False, loc='center right')
        save(fig, 'fig-matched-pdr.pdf')
        # The two reference comparisons in one row: native vs FLASH by frame size, then the
        # same-session ONVM set by chain length at 64 and 1024 B.
        native = [('Ours: native, 2 NFs', [r for r in ll if r['variant'] == 'combined_manager_native_only']),
                  ('FLASH (vanilla), 1 NF', [r for r in ll if r['variant'] == 'flash_vanilla'])]
        if all(rows for _, rows in native) and len(sizes) == 2:
            fig = plt.figure(figsize=(6.8, 2.25))
            grid = fig.add_gridspec(1, 3, wspace=0.28)
            a0 = fig.add_subplot(grid[0, 0])
            for i, (label, rows_) in enumerate(native):
                errorbars(a0, rows_, 'frame_size', label, marks[i + 3], color=('C2', 'C3')[i])
            size_axis(a0)
            a0.set_ylabel('PDR throughput (Mpps)')
            a0.set_ylim(bottom=0)
            a0.set_title('(a) Native chain vs FLASH', fontsize=8)
            a0.legend(fontsize=5.5, frameon=False, loc='lower left')
            a1 = fig.add_subplot(grid[0, 1])
            a2 = fig.add_subplot(grid[0, 2], sharey=a1)
            for ax, size, tag in ((a1, sizes[0], '(b)'), (a2, sizes[1], '(c)')):
                for i, (label, name, kind) in enumerate(session):
                    selected = [r for r in tables[name] if r.get('pdr_demonstrated') and r['kind'] == kind
                                and r['frame_size'] == size]
                    if selected:
                        errorbars(ax, selected, 'nfs', label, marks[i], ls='--' if i == 2 else '-',
                                  color=('C0', 'C1', '0.45')[i])
                ax.set_title(f'{tag} ONVM NFs, {size}-byte frames', fontsize=8)
                ax.set_xlabel('NFs in chain')
                ax.set_xticks([1, 2, 3, 4])
                ax.set_ylim(bottom=0)
            plt.setp(a2.get_yticklabels(), visible=False)
            handles, _ = a1.get_legend_handles_labels()
            a1.legend(handles, ['Ours: ONVM NFs', 'Stock ONVM, PMD with TX fix', 'Stock ONVM, PMD as shipped'],
                      fontsize=5.5, frameon=False, loc='center')
            save(fig, 'fig-references.pdf')
        rows = []
    if rows:
        sizes = sorted({r['frame_size'] for r in rows})
        fig, axes = plt.subplots(1, len(sizes), figsize=(3.4 if len(sizes) == 1 else 6.8, 2.2), sharey=True)
        axes = axes if len(sizes) > 1 else [axes]
        for ax, size in zip(axes, sizes):
            for i, kind in enumerate(kinds):
                selected = [r for r in rows if r['kind'] == kind and r['frame_size'] == size]
                if selected:
                    errorbars(ax, selected, 'nfs', selected[0]['system'], marks[i])
            ax.set_title(f'{size}-byte frames')
            ax.set_xlabel('NFs in chain')
            ax.set_xticks([1, 2, 3, 4])
            ax.set_ylim(bottom=0)
        axes[0].set_ylabel('PDR throughput (Mpps)')
        axes[-1].legend(fontsize=6, frameon=False)
        save(fig, 'fig-matched-pdr.pdf')

    # (3) full architecture (ONVM-to-native crossing) vs KNI: PDR by size and latency at 50% of PDR.
    o2a = [r for r in ll if r['variant'] == 'zero_copy_ipc_o2a']
    kni = [r for r in ll if r['variant'] == 'kni_physical_recirculation']
    copy = [r for r in tables.get('copy_crossing_pdr', []) if r.get('pdr_demonstrated')]
    if o2a or kni:
        fig, (ax, bx) = plt.subplots(1, 2, figsize=(6.8, 2.2))
        for i, (label, selected) in enumerate((('Ours: ONVM-to-native crossing', o2a),
                                               ('KNI recirculation crossing', kni))):
            if selected:
                errorbars(ax, selected, 'frame_size', label, marks[i])
        if copy:  # E1 control: same chain on XPM with a copying crossing
            errorbars(ax, copy, 'frame_size', 'Ours with a copying crossing', marks[2], ls='--')
        size_axis(ax)
        ax.set_ylabel('PDR throughput (Mpps)')
        ax.set_ylim(bottom=0)
        ax.legend(fontsize=6, frameon=False)
        lat = [r for r in tables.get('loss_load_latency', []) if abs(r['load_fraction_of_pdr'] - 0.5) < 1e-6
               and r['variant'] in ('zero_copy_ipc_o2a', 'kni_physical_recirculation')]
        for i, variant in enumerate(('zero_copy_ipc_o2a', 'kni_physical_recirculation')):
            for q, style in (('p50', '-'), ('p99', '--')):
                selected = sorted((r for r in lat if r['variant'] == variant and f'latency_{q}_us' in r),
                                  key=lambda r: r['frame_size'])
                if selected:
                    bx.plot([r['frame_size'] for r in selected], [r[f'latency_{q}_us'] for r in selected],
                            style, marker=marks[i], ms=3.5, lw=1.2, color=f'C{i}',
                            label=f"{'Ours' if i == 0 else 'KNI'} {q}")
        size_axis(bx)
        bx.set_yscale('log')
        bx.set_ylabel('Latency at 50% of PDR ($\\mu$s)')
        bx.legend(fontsize=6, frameon=False, ncol=2)
        fig.subplots_adjust(wspace=0.4)
        save(fig, 'fig-crossing.pdf')

    # Chain length on our manager (characterization, no baseline). Native and ONVM
    # chains on the eight NIC-local CPUs come from the matched stage; mixed chains
    # need up to nine cores and exist only in the chain stage, whose NF workers run
    # on the remote NUMA node, so its native chains are drawn as their reference.
    rows = [r for r in tables.get('chains_pdr', []) if r.get('pdr_demonstrated')]
    if rows:
        local = [r for r in matched if r['kind'] in ('native', 'onvm')]
        series = [('Native, NIC-local', [r for r in local if r['kind'] == 'native'], '-'),
                  ('ONVM, NIC-local', [r for r in local if r['kind'] == 'onvm'], '-'),
                  ('Native, remote node', [r for r in rows if r['kind'] == 'native'], '--'),
                  ('Mixed (O2A), remote node', [r for r in rows if r['kind'] == 'mixed-o2a'], '--')]
        sizes = sorted({r['frame_size'] for r in rows})
        fig, axes = plt.subplots(1, len(sizes), figsize=(3.4 if len(sizes) == 1 else 6.8, 2.2), sharey=True)
        axes = axes if len(sizes) > 1 else [axes]
        for ax, size in zip(axes, sizes):
            for i, (label, selected, style) in enumerate(series):
                selected = [r for r in selected if r['frame_size'] == size]
                if selected:
                    errorbars(ax, selected, 'nfs', label, marks[i], style)
            ax.set_title(f'{size}-byte frames')
            ax.set_xlabel('NFs in chain')
            ax.set_xticks([1, 2, 3, 4])
            ax.set_ylim(0, 1.1 * max(r['rx_mpps_max'] for _, chosen, _ in series for r in chosen))
        axes[0].set_ylabel('PDR throughput (Mpps)')
        axes[-1].legend(fontsize=6, frameon=False)
        save(fig, 'fig-chains-pdr.pdf')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--no-figures', action='store_true')
    parser.add_argument('--copy-crossing', type=Path,
                        help='ndrpdr base of the E1 control run (zero_copy_ipc_o2a with --crossing-copy)')
    parser.add_argument('--zero-crossing', type=Path,
                        help='ndrpdr base of E1z (zero_copy_ipc_o2a, zero-copy, on the E1 build)')
    parser.add_argument('--pmd-fixed', type=Path,
                        help='matched campaign of E2 (BENCH_ONVM_AFXDP_PMD=fixed, --kinds onvm-af-xdp)')
    parser.add_argument('--pmd-stock', type=Path,
                        help='matched campaign of the unfixed PMD in the follow-up period (--kinds onvm-af-xdp)')
    parser.add_argument('--xpm-matched', type=Path,
                        help='matched campaign of XPM (--kinds onvm native) in the same follow-up period')
    parser.add_argument('--e5-summary', type=Path,
                        help='e5-summary.json of the E5 correctness run (payload_scan -> aes_encrypt)')
    parser.add_argument('--copy-common', type=Path,
                        help='E1 at a shared load: copy and zero-copy runs with series.tsv')
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    tables = {}
    if (args.base / '01-loss-load/campaign-status.json').exists():
        tables['loss_load_pdr'], tables['loss_load_latency'] = loss_load(args.base)
    if (args.base / '02-chain-length/campaign-status.json').exists():
        tables['chains_pdr'], tables['chains_latency'] = staged(
            args.base, '02-chain-length', {'native': 'Ours: native NFs', 'onvm': 'Ours: ONVM NFs',
                                          'mixed-o2a': 'Ours: mixed chain (O2A crossing)'})
    if args.copy_crossing:
        protocol = json.loads((args.copy_crossing / 'acquisition-manifest.json').read_text())['protocol']
        if protocol.get('crossing_handoff') != 'copy':
            raise SystemExit(f'{args.copy_crossing}: not a copying-crossing campaign')
        rows, lat = loss_load(None, args.copy_crossing)
        if any(r['variant'] != 'zero_copy_ipc_o2a' for r in rows):
            raise SystemExit('copying-crossing campaign must contain only zero_copy_ipc_o2a')
        tables['copy_crossing_pdr'], tables['copy_crossing_latency'] = rows, lat
    if args.zero_crossing:
        protocol = json.loads((args.zero_crossing / 'acquisition-manifest.json').read_text())['protocol']
        if protocol.get('crossing_handoff', 'zero-copy') != 'zero-copy':
            raise SystemExit(f'{args.zero_crossing}: not a zero-copy crossing campaign')
        tables['zero_crossing_pdr'], tables['zero_crossing_latency'] = loss_load(None, args.zero_crossing)
        if not args.copy_crossing:
            raise SystemExit('--zero-crossing needs --copy-crossing: its only use is the same-build ratio')
        same_build(args.copy_crossing, args.zero_crossing)
    if args.pmd_fixed:
        protocol = json.loads((args.pmd_fixed / 'acquisition-manifest.json').read_text())['protocol']
        if protocol.get('onvm_af_xdp_pmd') != 'fixed':
            raise SystemExit(f'{args.pmd_fixed}: not a fixed-PMD matched campaign')
        tables['pmd_fixed_pdr'], tables['pmd_fixed_latency'] = staged(args.pmd_fixed.parent, args.pmd_fixed.name, MATCHED)
    if args.pmd_stock:
        protocol = json.loads((args.pmd_stock / 'acquisition-manifest.json').read_text())['protocol']
        if protocol.get('onvm_af_xdp_pmd', 'stock') != 'stock':
            raise SystemExit(f'{args.pmd_stock}: not an unfixed-PMD matched campaign')
        tables['pmd_stock_pdr'], tables['pmd_stock_latency'] = staged(args.pmd_stock.parent, args.pmd_stock.name, MATCHED)
    if args.xpm_matched:
        if not (args.pmd_fixed and args.pmd_stock):
            raise SystemExit('--xpm-matched needs --pmd-fixed and --pmd-stock from the same period')
        same_epoch([args.xpm_matched, args.pmd_fixed, args.pmd_stock])
        tables['xpm_matched_pdr'], tables['xpm_matched_latency'] = staged(args.xpm_matched.parent, args.xpm_matched.name, MATCHED)
    if args.copy_common:
        tables['copy_common'] = common_load(args.copy_common)
    if args.e5_summary:
        data = args.e5_summary.read_bytes()
        e5 = json.loads(data)
        bad = {k: e5.get(k) for k in ('missing', 'duplicates', 'payload_corrupted', 'payload_not_encrypted',
                                      'signature_delivered', 'header_mismatch', 'wrong_length', 'wrong_mac',
                                      'unknown_sequence') if e5.get(k)}
        if not e5.get('passed') or e5.get('errors') or bad or e5['valid'] != e5['expected_delivered']:
            raise SystemExit(f'{args.e5_summary}: E5 did not pass: {bad or e5.get("errors")}')
        tables['e5'] = [dict(sent=e5['sent'], flows=e5['manifest']['flows'],
                             blocked_flows=len(e5['manifest']['blocked_flows']),
                             expected_delivered=e5['expected_delivered'],
                             expected_dropped=e5['expected_dropped'], valid=e5['valid'])]
        PROVENANCE.append(dict(stage=args.e5_summary.parent.name, result='E5 upstream-NF correctness',
                               records=[dict(relative=args.e5_summary.name,
                                             sha256=hashlib.sha256(data).hexdigest())]))
    if (args.base / '04-matched-stock-kernel/campaign-status.json').exists():
        tables['matched_pdr'], tables['matched_latency'] = staged(args.base, '04-matched-stock-kernel', MATCHED)
        tables['matched_survey_peaks'] = survey_peaks(args.base, '04-matched-stock-kernel')
    for name, rows in tables.items():
        write_csv(args.out / f'{name}.csv', rows)
    (args.out / 'interval-method.txt').write_text(
        'Each value is the median of five independent runs; error bars and _min/_max columns are the\n'
        'minimum-maximum range of those runs (93.75% coverage of the median under independence).\n')
    count = macros(args.out, tables)
    sequence = args.base / 'sequence-status.json'
    manifests = {}
    for stage in sorted(args.base.glob('0*/acquisition-manifest.json')):
        manifests[stage.parent.name] = hashlib.sha256(stage.read_bytes()).hexdigest()
    (args.out / 'provenance.json').write_text(json.dumps(dict(
        campaign=args.base.name,
        harness_git_sha=json.loads(sequence.read_text()).get('harness_git_sha') if sequence.exists() else None,
        acquisition_manifest_sha256=manifests,
        checks=dict(runs=RUNS, pdr_loss_pct=PDR_LOSS_PCT, rate_tolerance=RATE_TOLERANCE,
                    evidence='sha256 of point.json equals the campaign-recorded evidence_sha256; classification valid'),
        results=PROVENANCE), indent=1) + '\n')
    if not args.no_figures:
        figures(args.out, tables)
    print({name: len(rows) for name, rows in tables.items()}, 'macros', count)


if __name__ == '__main__':
    main()
