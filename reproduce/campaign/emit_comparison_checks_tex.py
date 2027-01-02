#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Generate the macros that qualify the 25 December comparisons.

They cover the survey effort behind the 1518-byte adapter comparison, rates that
one failed trial lowered, the cycles that polling cores use, and the shared-IRQ
control beside other measurements of the same classifier chain.
"""
import argparse
import csv
from pathlib import Path
from statistics import median

SIZES = (64, 128, 1024, 1518)


def load(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def bracket(rows, variant, size, family='adapter'):
    """Return the survey rate count, best passing rate, and lowest failing rate above it."""
    verdicts = {}
    for row in rows:
        if (row['family'], row['variant'], row['phase']) == (family, variant, 'survey') and int(row['frame_bytes']) == size:
            verdicts.setdefault(int(row['target_pps']), []).append(float(row['loss_pct']) <= .1)
    low = max(rate for rate, passed in verdicts.items() if passed.count(True) >= 2)
    high = min(rate for rate, passed in verdicts.items() if passed.count(False) >= 2 and rate > low)
    return len(verdicts), low, high


def groups(rows, family, variant, size):
    """Return the confirmation trials of each candidate rate, highest rate first."""
    found = {}
    for row in rows:
        if (row['family'], row['variant'], row['phase']) == (family, variant, 'confirmation') and int(row['frame_bytes']) == size:
            found.setdefault(int(row['target_pps']), []).append(row)
    return [found[rate] for rate in sorted(found, reverse=True)]


def delivered(rows):
    return median(float(row['delivered_mpps']) for row in rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trials', type=Path, required=True, help='confirmation-trials.csv')
    parser.add_argument('--points', type=Path, required=True, help='compact-review-points.csv')
    parser.add_argument('--earlier', type=Path, required=True, help='benchmark-update-values.csv')
    parser.add_argument('--references', type=Path, required=True, help='review3-reference-trials.csv')
    parser.add_argument('--inline', type=Path, required=True, help='egress-inline-trials.csv')
    parser.add_argument('--sessions', type=Path, required=True, help='adapter-session-trials.csv')
    parser.add_argument('--recovery', type=Path, required=True, help='revision-recovery.csv')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    trials, points = load(args.trials), load(args.points)
    earlier = {row['quantity']: row['value'] for row in load(args.earlier)}
    values = {}

    for name, variant in (('xpm', 'xpm-redirect'), ('fused', 'adapter-fused')):
        count, low, high = bracket(trials, variant, 1518)
        values[f'check-{name}-1518-rates'] = str(count)
        values[f'check-{name}-1518-bracket'] = f'{100 * (high / low - 1):.1f}'
        if name == 'fused':
            limit = .98 * high / 1e6
    xpm = delivered(groups(trials, 'adapter', 'xpm-redirect', 1518)[-1])
    values['check-fused-1518-limit'] = f'{limit:.2f}'
    values['check-lead-1518-least'] = f'{100 * (xpm / limit - 1):.1f}'

    for name, family, variant in (('copy', 'copy', 'copy'), ('classifier', 'adapter', 'xpm-classifier')):
        first, second = groups(trials, family, variant, 1518)
        if [sum(float(row['loss_pct']) <= .1 for row in group) for group in (first, second)] != [4, 5]:
            raise ValueError(f'Expected four and five passing trials for {variant}')
        values[f'check-{name}-1518-first'] = f"{int(first[0]['target_pps']) / 1e6:.3f}"
    transfer = delivered(groups(trials, 'copy', 'transfer', 1518)[-1])
    values['check-copy-1518-gain-first'] = f"{100 * (transfer / float(values['check-copy-1518-first']) - 1):.0f}"

    for name, variant in (('xpm', 'xpm-redirect'), ('fused', 'adapter-fused')):
        rates = []
        for size in SIZES:
            rows = [row for row in points if (row['family'], row['variant'], row['phase']) == ('adapter', variant, 'common')
                    and int(row['frame_bytes']) == size]
            rates.append(median(float(row['cycles_per_packet']) * float(row['delivered_mpps']) for row in rows) / 1000)
        values[f'check-{name}-cycles-min'] = f'{min(rates):.1f}'
        values[f'check-{name}-cycles-max'] = f'{max(rates):.1f}'

    # The classifier chain at 64 B in every other session with a shared IRQ core.
    confirmed = [row for row in trials if row['confirmed_group'] == '1']
    others = [float(earlier['e5-transfer-64-pdr']), float(earlier['e2-xpm-classifier-64']),
              delivered(groups(confirmed, 'copy', 'transfer', 64)[0]),
              delivered(groups(confirmed, 'adapter', 'xpm-classifier', 64)[0])]
    split = float(earlier['e3-split-64-pdr'])
    values['check-classifier-64-min'] = f'{min(others):.2f}'
    values['check-classifier-64-max'] = f'{max(others):.2f}'
    values['check-split-64-gain-min'] = f'{100 * (split / max(others) - 1):.0f}'
    values['check-split-64-gain-max'] = f'{100 * (split / min(others) - 1):.0f}'
    for size in (128, 1024):
        gain = 100 * (float(earlier[f'e3-split-{size}-pdr']) / float(earlier[f'e3-shared-{size}-pdr']) - 1)
        values[f'check-split-{size}-gain'] = f'{gain:.0f}'

    # Copying at 128 B: the higher candidate rate that failed on 25 December.
    values['check-copy-128-first'] = f"{int(groups(trials, 'copy', 'copy', 128)[0][0]['target_pps']) / 1e6:.3f}"

    # ONVM on the repaired PMD at 64 B: the rate before its 10% back-off.
    references = load(args.references)
    chain = [row for row in references if (row['stage'], row['frame_bytes'], row['phase']) == ('onvm-pmd-1nf', '64', 'confirmation')]
    baseline = [row for row in chain if row['system'] == 'onvm-af-xdp']
    first_rate = max(int(row['target_pps']) for row in baseline)
    failed = [float(row['loss_pct']) for row in baseline if int(row['target_pps']) == first_rate and float(row['loss_pct']) > .1]
    xpm = delivered(row for row in chain if row['system'] == 'onvm' and row['confirmed_group'] == '1')
    values['check-pmd-64-first'] = f'{first_rate / 1e6:.3f}'
    values['check-pmd-64-failed'] = ('zero', 'one', 'two', 'three', 'four', 'five')[len(failed)]
    values['check-pmd-64-loss'] = f'{max(failed):.2f}'
    values['check-pmd-64-gap'] = f'{100 * (1 - xpm * 1e6 / first_rate):.0f}'

    # Stock ONVM at 1024 B against the later confirmed XPM rate of the same chain.
    stock = delivered(row for row in points if (row['family'], row['variant'], row['phase']) == ('one-nf', 'stock-onvm', 'pdr')
                      and row['frame_bytes'] == '1024')
    later = delivered(row for row in references if (row['stage'], row['system'], row['frame_bytes'])
                      == ('onvm-pmd-1nf', 'onvm', '1024') and row['confirmed_group'] == '1')
    values['check-bypass-1024-later'] = f'{stock / later:.1f}'
    cycles = []
    for size in ('64', '1024'):
        pair = {variant: [row for row in points if (row['family'], row['variant'], row['phase'], row['frame_bytes'])
                          == ('one-nf', variant, 'common', size)] for variant in ('onvm', 'stock-onvm')}
        for name, variant in (('xpm', 'onvm'), ('stock', 'stock-onvm')):
            values[f'check-bypass-p99-{name}-{size}'] = f"{median(float(row['p99_us']) for row in pair[variant]):.1f}"
        cost = {variant: median(float(row['cycles_per_packet']) for row in rows) for variant, rows in pair.items()}
        cycles.append(100 * (cost['onvm'] / cost['stock-onvm'] - 1))
    values['check-bypass-cycles-min'], values['check-bypass-cycles-max'] = f'{min(cycles):.0f}', f'{max(cycles):.0f}'

    # Saturated rates (more than 5% loss) of the single-kind chains need no search.
    def saturated(rows, **match):
        return median(float(row['delivered_mpps']) for row in rows if row['classification'] == 'valid'
                      and float(row['loss_pct'] or 0) > 5 and all(row[key] == value for key, value in match.items()))
    gaps = [100 * (1 - saturated(references, stage=stage, system='onvm', frame_bytes=size)
                   / saturated(references, stage=stage, system='onvm-af-xdp', frame_bytes=size))
            for stage in ('onvm-pmd-1nf', 'onvm-pmd-4nf') for size in ('64', '1024')]
    values['check-saturated-onvm-min'], values['check-saturated-onvm-max'] = f'{min(gaps):.0f}', f'{max(gaps):.0f}'
    flash = saturated(references, stage='flash-native', system='xpm-native', frame_bytes='1024') / saturated(
        references, stage='flash-native', system='flash', frame_bytes='1024')
    values['check-saturated-flash-1024'] = f'{100 * (1 - flash):.0f}'

    # Copying at 1518 B: saturated rates, and the bound that the lowest failing survey rate allows.
    overloaded = saturated(trials, variant='xpm-classifier', frame_bytes='1518') / saturated(trials, variant='copy', frame_bytes='1518')
    values['check-copy-1518-saturated-gain'] = f'{100 * (overloaded - 1):.0f}'
    _, _, high = bracket(trials, 'copy', 1518, 'copy')
    values['check-copy-1518-least'] = f'{100 * (transfer / (.98 * high / 1e6) - 1):.0f}'

    # Fixed 3.0 Mpps trials of the driver-flag experiment that end above the loss limit.
    inline = [row for row in load(args.inline) if (row['system'], row['phase']) == ('xpm-redirect', 'fixed') and row['loss_pct']]
    disabled = [float(row['loss_pct']) for row in inline if row['flag'] == 'off' and row['frame_bytes'] in ('128', '192', '256')]
    values['check-off-trials'] = str(len(disabled))
    values['check-off-failed'] = str(sum(loss > .1 for loss in disabled))
    values['check-off-loss'] = f'{max(disabled):.2f}'

    # The classifier build against the fused adapter, in every session that ran it.
    with args.sessions.open() as stream:
        later = [row for row in csv.DictReader(stream) if row['session'] not in ('17-18 Dec', '19 Dec')]
    behind = []
    for size in (64, 1024, 1518):
        latest = [delivered(groups(trials, 'adapter', variant, size)[-1]) for variant in ('xpm-classifier', 'adapter-fused')]
        first = [float(earlier[f'e2-{variant}-{size}']) for variant in ('xpm-classifier', 'adapter-fused')]
        behind += [100 * (1 - xpm / adapter) for xpm, adapter in (latest, first)]
        for session in dict.fromkeys(row['session'] for row in later):
            pair = [[float(row['delivered_mpps']) for row in later if row['session'] == session
                     and row['variant'] == variant and int(row['frame_bytes']) == size
                     and row['confirmed_group'] == '1'] for variant in ('xpm-classifier', 'adapter-fused')]
            if all(pair):
                behind.append(100 * (1 - median(pair[0]) / median(pair[1])))
    print('classifier below the fused adapter %', [round(gap, 1) for gap in behind])
    values['check-classifier-behind-min'], values['check-classifier-behind-max'] = f'{min(behind):.0f}', f'{max(behind):.0f}'

    # Redirect-only p99 RTT at 1518 B, at the common load and at the confirmed rate.
    delay = {}
    for row in points:
        if row['variant'] == 'xpm-redirect' and row['frame_bytes'] == '1518' and row['p99_us'] and float(row['loss_pct']) <= .1:
            delay.setdefault(int(row['target_pps']), []).append(float(row['p99_us']))
    values['check-p99-1518-light'], values['check-p99-1518-heavy'] = (f'{median(delay[rate]):.0f}' for rate in (min(delay), max(delay)))

    # Recovery by workload, and the packets that arrive during the receive gap.
    recovery = load(args.recovery)
    if sorted(row['signal'] for row in recovery) != ['KILL'] * 10 + ['TERM'] * 10:
        raise ValueError('Expected ten trials per signal')
    single = [float(row['gap_ms']) for row in recovery if row['variant'] == 'combined_manager_onvm_only']
    mixed = [float(row['gap_ms']) for row in recovery if row['variant'] != 'combined_manager_onvm_only']
    values['check-gap-single'], values['check-gap-mixed'] = f'{median(single):.0f}', f'{median(mixed):.0f}'
    arrivals = [float(row['gap_ms']) * int(row['target_pps']) / 1000 for row in recovery]
    values['check-gap-arrivals-min'] = f'{min(arrivals) / 1000:.0f}'
    values['check-gap-arrivals-max'] = f'{max(arrivals) / 1000:.0f}'

    args.out.write_text('% Generated by reproduce/campaign/emit_comparison_checks_tex.py.\n' + ''.join(
        f'\\expandafter\\def\\csname res@{key}\\endcsname{{{value}}}\n' for key, value in sorted(values.items())))


if __name__ == '__main__':
    main()
