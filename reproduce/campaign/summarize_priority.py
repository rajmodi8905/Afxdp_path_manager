#!/usr/bin/env python3
"""Aggregate the single-queue review campaigns and plot adapter loss curves."""
import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
import random
from statistics import median


def read(path):
    return json.loads(path.read_text())


def validated(records):
    if len(records) != 5 or any(not row['correctness_pass'] or not row['cleanup_verified']
                               or not row['generator_rate_pass'] or row['loss_pct'] > .1 for row in records):
        raise ValueError('Expected exactly five audited passing trials')
    return [row['rx_mpps'] for row in records]


def add_campaign(directory, family, groups):
    state_path = directory / 'campaign-status.json'
    if not state_path.exists():
        return
    state = read(state_path)
    if state['status'] != 'complete':
        return
    points = {r['relative']: r for r in state['points']}
    for case in state['cases'].values():
        plan, size, pdr = case['plan'], case['frame_size'], case['pdr']
        if pdr['rate_pps'] is None:
            continue
        groups[family, plan['kind'], size].append(validated([points[key]['result'] for key in pdr['records']]))


def add_copy(directory, groups):
    for path in sorted(directory.glob('copy-transfer-*-pdr.json')):
        size = int(path.name.split('-')[2])
        for mode, value in read(path).items():
            groups['copy-transfer', mode, size].append(validated(value['attempts'][-1]['records']))


def add_references(directory, groups):
    for session in sorted(directory.glob('session-*')):
        for variant in sorted(session.iterdir()):
            if not variant.is_dir():
                continue
            for path in sorted(variant.glob('pdr-*.json')):
                size = int(path.stem.split('-')[1])
                groups['reference', variant.name, size].append(validated(read(path)['attempts'][-1]['records']))


def estimate(groups, rng):
    samples = []
    for _ in range(10000):
        selected = rng.choices(groups, k=len(groups))
        samples.append(median(median(rng.choices(group, k=len(group))) for group in selected))
    samples.sort()
    return median(median(group) for group in groups), samples[249], samples[9749]


def loss_plot(directories, output):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(2, 2, figsize=(6.8, 4.8), sharey=True)
    profiles = ('xpm-redirect', 'xpm-classifier', 'adapter-fused', 'adapter-dedicated')
    colors = dict(zip(profiles, ('#0072b2', '#009e73', '#d55e00', '#cc79a7')))
    for size, ax in zip((64, 128, 1024, 1518), axes.flat):
        for index, directory in enumerate(directories):
            state = read(directory / 'campaign-status.json')
            if state['status'] != 'complete':
                continue
            for profile in profiles:
                points = [r['result'] for r in state['points'] if r['classification'] == 'valid'
                          and r['identity'][0] == profile and r['identity'][3] == size
                          and (r['identity'][6] == 'survey' or r['identity'][6].startswith(('e2-pdr-', 'compact-pdr-')))]
                if points:
                    ax.scatter([p['offered_mpps'] for p in points], [p['loss_pct'] for p in points], s=9,
                               marker=('o', 's', '^')[index % 3], color=colors[profile], alpha=.48,
                               label=profile if index == 0 else None)
        ax.axhline(.1, color='gray', linewidth=.8, linestyle='--')
        ax.set(yscale='symlog', ylim=(-.001, 110), title=f'{size} B')
        ax.set_yscale('symlog', linthresh=.01)
        ax.grid(alpha=.2)
    handles, labels = axes[0, 0].get_legend_handles_labels()
    fig.legend(handles, labels, loc='upper center', ncols=2, frameon=False, fontsize=8)
    fig.supxlabel('Actual offered rate (Mpps)'); fig.supylabel('Unintended loss (%)')
    fig.tight_layout(rect=(0, 0, 1, .90)); fig.savefig(output)


def plot_model(rows, output):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    confirmed = [row for row in rows if row['confirmed']]
    if not confirmed:
        return
    fig, ax = plt.subplots(figsize=(4.5, 3.5))
    for profile, marker in [('xpm-redirect', 'o'), ('xpm-classifier', 's')]:
        values = [r for r in confirmed if r['profile'] == profile]
        ax.scatter([r['measured_pdr_mpps'] for r in values], [r['predicted_pdr_mpps'] for r in values],
                   marker=marker, label=profile)
    limit = 1.05 * max(max(r['measured_pdr_mpps'], r['predicted_pdr_mpps']) for r in confirmed)
    ax.plot([0, limit], [0, limit], '--', color='gray')
    ax.set(xlim=(0, limit), ylim=(0, limit), xlabel='Measured confirmed PDR (Mpps)', ylabel='Predicted PDR (Mpps)')
    ax.legend(); fig.tight_layout(); fig.savefig(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--primary', type=Path, required=True)
    parser.add_argument('--references', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    groups = defaultdict(list)
    e2 = [args.primary / f'e2-session-{i}' for i in (1, 2, 3)]
    for directory in e2:
        add_campaign(directory, 'adapter', groups)
    for i in (1, 2, 3):
        add_campaign(args.primary / f'matched-session-{i}', 'one-nf', groups)
    add_copy(args.primary / 'copy-transfer', groups)
    add_references(args.references, groups)
    rng = random.Random(20261225)
    rows = []
    for (family, variant, size), group in sorted(groups.items()):
        value, low, high = estimate(group, rng)
        rows.append({'family': family, 'variant': variant, 'frame_bytes': size, 'sessions': len(group),
                     'median_mpps': round(value, 6), 'ci95_low': round(low, 6), 'ci95_high': round(high, 6),
                     'ci_scope': 'session and repeat' if len(group) > 1 else 'within session only'})
    if not rows:
        raise RuntimeError('No complete audited confirmation groups')
    with (args.output / 'single-queue-summary.csv').open('w') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator='\n'); writer.writeheader(); writer.writerows(rows)
    lines = ['# Single-queue campaign summary', '',
             'Median of session medians and 95% hierarchical bootstrap intervals. Only complete, audited five-run PDR groups are included.', '',
             '| Experiment | Variant | Frame bytes | Sessions | Median Mpps | 95% CI |', '|---|---|---:|---:|---:|---:|']
    for row in rows:
        lines.append(f"| {row['family']} | {row['variant']} | {row['frame_bytes']} | {row['sessions']} | {row['median_mpps']:.3f} | {row['ci95_low']:.3f}–{row['ci95_high']:.3f} |")
    (args.output / 'single-queue-summary.md').write_text('\n'.join(lines) + '\n')
    complete = [directory for directory in e2 if (directory / 'campaign-status.json').is_file()
                and read(directory / 'campaign-status.json')['status'] == 'complete']
    if complete:
        loss_plot(complete, args.output / 'adapter-loss-curves.pdf')
    heldout = args.primary / 'irq-model-compact/heldout-results.json'
    if heldout.is_file():
        plot_model(read(heldout), args.output / 'irq-model-heldout.pdf')


if __name__ == '__main__':
    main()
