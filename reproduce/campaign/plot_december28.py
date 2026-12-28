#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Figures of the 28 December experiments: NF cost, and recovery after an overload."""
import argparse
import csv
from pathlib import Path

from score_nf_cost import DEMAND_NS, load, saturated

SYSTEMS = (('transfer', 'XPM, transfer', '#0072b2', 'o'), ('copy', 'XPM, copying', '#555555', 'D'),
           ('adapter-fused', 'Fused adapter', '#d55e00', '^'), ('adapter-dedicated', 'Dedicated adapter', '#aa4499', 'x'))
# Offered rate after the overload as a share of the slow rate, ordered, so one hue.
SHARES = (('0.8', '#9ecae1', (118, 34.5)), ('0.9', '#4292c6', (242, 34.5)), ('0.95', '#08519c', (610, 13)))   # share, color, label
POOL_FRAMES = 32768


def style(axis, xlabel, ylabel):
    axis.set_xlabel(xlabel, fontsize=8.5)
    axis.set_ylabel(ylabel, fontsize=8.5)
    axis.tick_params(labelsize=8)
    axis.grid(alpha=.2)
    for side in ('top', 'right'):
        axis.spines[side].set_visible(False)


def nf_cost(plt, trials, out):
    """Left: busy work of a known length. Right: a real scanner that reads more of the payload."""
    has_scan = any(row['experiment'] == 'scan-depth' for row in trials)
    figure, axes = plt.subplots(1, 1 + has_scan, figsize=(5.4, 2.2), layout='constrained', sharey=True, squeeze=False)
    left, right = axes[0][0], axes[0][-1]
    rate = saturated(trials, 'nf-cost')
    works = sorted({key[2] for key in rate})
    grid = range(0, max(works) + 1, 5)
    scan = {key[::2]: value for key, value in saturated(trials, 'scan-depth', 'scan_bytes').items()}
    depths = sorted({depth for _, depth in scan})
    crossover = 1000 / rate['copy', 1518, 0] - DEMAND_NS
    left.axvline(crossover, color='#888888', linewidth=.8, linestyle=':')
    left.annotate(f'copy cost,\n{crossover:.0f} ns', (crossover, .12), xytext=(4, 0), textcoords='offset points', fontsize=7.5)
    for name, label, color, marker in SYSTEMS:
        points = {'s': 22, 'marker': marker, 'zorder': 3, 'linewidth': 1.1,
                  **({'color': color} if marker == 'x' else {'facecolor': 'white', 'edgecolor': color})}
        real = {'transfer': 'xpm-redirect', 'copy': 'xpm-copy'}.get(name, name)
        left.scatter(works, [rate[name, 1518, w] for w in works], label=label, **points)
        if has_scan:
            right.scatter(depths, [scan[real, depth] for depth in depths], **points)
        if name in ('transfer', 'copy'):
            left.plot(grid, [min(rate[name, 1518, 0], 1000 / (DEMAND_NS + w)) for w in grid], color=color, linewidth=1.1, zorder=1)
    if has_scan:
        # The registered expectation for copying: its own rate, or that of transfer once the scanner is slower.
        right.plot(depths, [min(scan['xpm-copy', depths[0]], scan['xpm-redirect', depth]) for depth in depths],
                   color='#555555', linewidth=1.1, zorder=1)
        right.set(xlim=(0, max(depths) + 64), xticks=[depth for depth in depths if depth != 64])
        style(right, 'Payload bytes that the scanner reads', '')
    left.set(ylim=(0, None), xlim=(-40, max(works) + 40), xticks=range(0, max(works) + 1, 400))
    style(left, 'Added work in one NF (ns per packet)', 'Delivered (Mpps)')
    figure.legend(*left.get_legend_handles_labels(), frameon=False, fontsize=8, ncols=4, loc='outside upper center',
                  handletextpad=.3, columnspacing=1.2)
    figure.savefig(out, metadata={'CreationDate': None})


def recovery(plt, series, out):
    figure, axis = plt.subplots(figsize=(5.4, 1.95), layout='constrained')
    for share, color, place in SHARES:
        chosen = [row for row in series if (row['frame_bytes'], row['flag'], row['lead'], row['share']) == ('192', 'on', 'overload', share)]
        spare = (int(chosen[0]['slow_pps']) - int(chosen[0]['tested_pps'])) / 1000   # packets per ms
        end = POOL_FRAMES / spare
        axis.plot([0, end, 1000], [0, POOL_FRAMES / 1000, POOL_FRAMES / 1000], color='#888888', linewidth=.8, linestyle='--', zorder=1)
        for repeat in sorted({row['repeat'] for row in chosen}):
            trial = [row for row in chosen if row['repeat'] == repeat and int(row['time_ms']) <= 1000]
            axis.plot([int(row['time_ms']) for row in trial], [int(row['extra_packets']) / 1000 for row in trial],
                      color=color, linewidth=1.3, alpha=.8, zorder=2)
        axis.text(*place, f'{float(share):.2f} X', fontsize=8, ha='center')
    axis.annotate('one buffer pool', (1000, POOL_FRAMES / 1000), xytext=(0, 5), textcoords='offset points', fontsize=8, ha='right')
    axis.set(ylim=(0, 40), xlim=(0, 1000))
    style(axis, 'Time after the overload ends (ms)', 'Backlog served\n(thousand packets)')
    figure.savefig(out, metadata={'CreationDate': None})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trials', type=Path, required=True, help='december28-trials.csv')
    parser.add_argument('--series', type=Path, required=True, help='copy-state-series.csv')
    parser.add_argument('--nf-cost', type=Path)
    parser.add_argument('--recovery', type=Path)
    args = parser.parse_args()
    import matplotlib
    matplotlib.use('Agg')
    matplotlib.rcParams['pdf.fonttype'] = 42
    import matplotlib.pyplot as plt
    if args.nf_cost:
        nf_cost(plt, load(args.trials), args.nf_cost)
    if args.recovery:
        with args.series.open() as stream:
            recovery(plt, list(csv.DictReader(stream)), args.recovery)


if __name__ == '__main__':
    main()
