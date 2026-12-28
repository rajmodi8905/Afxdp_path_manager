#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Score the registered predictions N1-N3, R1-R3, K1-K2, L1-L3 and Z1-Z2 from december28-trials.csv."""
import argparse
import csv
from pathlib import Path
from statistics import median

DEMAND_NS = 33   # native NF demand at 90% load, reported before these experiments


def load(path):
    with path.open() as stream:
        return [row for row in csv.DictReader(stream) if row['state'] == 'valid']


def saturated(rows, experiment, setting='added_ns'):
    groups = {}
    for row in rows:
        if row['experiment'] == experiment and row['phase'] == 'saturated':
            groups.setdefault((row['system'], int(row['frame_bytes']), int(row[setting] or 0)), []).append(float(row['delivered_mpps']))
    return {key: median(values) for key, values in groups.items()}


def score(rows):
    """prediction -> (holds, detail); a prediction without data is left out."""
    results, rate = {}, saturated(rows, 'nf-cost')
    works = sorted({key[2] for key in rate})
    if works:
        def predicted(system, work):
            free = rate[system, 1518, 0]
            return min(free, 1000 / (DEMAND_NS + work)) if work else free
        errors = {(system, work): 100 * (rate[system, 1518, work] / predicted(system, work) - 1)
                  for system in ('transfer', 'copy') for work in works if work}
        results['N1'] = max(map(abs, errors.values())) <= 7, {key: round(value, 1) for key, value in errors.items()}
        crossover = 1000 / rate['copy', 1518, 0] - DEMAND_NS
        leads = {work: 100 * (rate['transfer', 1518, work] / rate['copy', 1518, work] - 1) for work in works}
        results['N2'] = all(lead <= 5 for work, lead in leads.items() if work >= crossover + 100), \
            {'crossover_ns': round(crossover), **{work: round(lead, 1) for work, lead in leads.items()}}
    confirmed = {}
    for row in rows:
        if row['experiment'] == 'real-chain-nf_router' and row['confirmed_group'] == '1' and row['frame_bytes'] == '1518':
            confirmed.setdefault(row['system'], []).append(float(row['delivered_mpps']))
    if {'xpm-redirect', 'xpm-copy'} <= set(confirmed):
        gain = 100 * (median(confirmed['xpm-redirect']) / median(confirmed['xpm-copy']) - 1)
        results['N3'] = gain >= 10, {'gain_pct': round(gain, 1)}
    scan = {key[::2]: value for key, value in saturated(rows, 'scan-depth', 'scan_bytes').items()}
    depths = sorted({depth for _, depth in scan})
    if depths:
        first, full = depths[0], depths[-1]
        transfer, copy = ({depth: scan[name, depth] for depth in depths} for name in ('xpm-redirect', 'xpm-copy'))
        gain = {depth: 100 * (transfer[depth] / copy[depth] - 1) for depth in depths}
        errors = {depth: 100 * (copy[depth] / min(copy[first], transfer[depth]) - 1) for depth in depths}
        results['R1'] = gain[first] >= 25, {depth: round(value, 1) for depth, value in gain.items()}
        results['R2'] = max(map(abs, errors.values())) <= 7, {depth: round(value, 1) for depth, value in errors.items()}
        drop = 100 * (1 - transfer[full] / transfer[first])
        results['R3'] = drop >= 10, {'drop_pct': round(drop, 1)}
    program = saturated(rows, 'program-cost')
    if program:
        slow = {size: program['xpm-classifier', size, 0] for size in (64, 1024)}
        gaps = {size: 100 * (1 - slow[size] / program['xpm-redirect', size, 0]) for size in slow}
        results['K1'] = min(slow.values()) >= 3.6, {size: round(value, 3) for size, value in slow.items()}
        results['K2'] = max(gaps.values()) <= 10, {size: round(gap, 1) for size, gap in gaps.items()}
    results |= capacity(rows)
    return results


def confirmed_rates(rows, experiment, setting):
    groups = {}
    for row in rows:
        if row['experiment'] == experiment and row['confirmed_group'] == '1':
            groups.setdefault((row['system'], int(row[setting] or 0)), []).append(float(row['delivered_mpps']))
    return {key: median(values) for key, values in groups.items()}


def capacity(rows):
    """L1-L3 and Z1-Z2. A cell in which a system has no confirmed rate leaves the prediction open."""
    results = {}
    overload = {(system, work): rate for (system, _, work), rate in saturated(rows, 'nf-cost').items()}
    adapters = ('adapter-dedicated', 'adapter-fused')

    def verdict(name, found, holds):
        if found and all(value is not None for value in found.values()):
            results[name] = holds(found), {key: round(value, 1) for key, value in found.items()}

    def ratio(one, two):
        return 100 * (one / two - 1) if one and two else None

    cost = confirmed_rates(rows, 'capacity-by-cost', 'added_ns')
    works = sorted({work for _, work in cost})
    if {200, 400, 600} <= set(works):
        verdict('L1', {work: ratio(cost.get(('transfer', work)), overload.get(('transfer', work))) for work in (200, 400, 600)},
                lambda found: min(found.values()) >= -10)
        verdict('L2', {(system, work): ratio(cost.get((system, work)), overload.get((system, work))) for system in adapters for work in (200, 400, 600)},
                lambda found: min(found.values()) >= 5)
        verdict('L3', {(system, work): ratio(cost.get(('transfer', work)), cost.get((system, work))) for system in adapters for work in works},
                lambda found: min(found.values()) >= 0)
    size = confirmed_rates(rows, 'capacity-by-size', 'frame_bytes')
    if {64, 512, 1024} <= {frame for _, frame in size}:
        verdict('Z1', {frame: ratio(size.get(('transfer', frame)), size.get(('copy', frame))) for frame in (64, 512, 1024)},
                lambda found: found[1024] >= 40 and found[512] >= 10 and abs(found[64]) <= 10)
        # 1518 bytes was measured in capacity-by-cost without added work
        full = {system: size.get((system, 1518)) or cost.get((system, 0)) for system in ('transfer',) + adapters}
        verdict('Z2', {(system, frame): ratio(full['transfer'], full[system]) if frame == 1518
                       else ratio(size.get(('transfer', frame)), size.get((system, frame))) for system in adapters for frame in (64, 512, 1024, 1518)},
                lambda found: min(found.values()) >= 0)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trials', type=Path)
    for name, (holds, detail) in score(load(parser.parse_args().trials)).items():
        print(name, 'holds' if holds else 'REFUTED', detail)


if __name__ == '__main__':
    main()
