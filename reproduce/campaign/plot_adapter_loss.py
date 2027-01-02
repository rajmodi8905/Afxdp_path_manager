#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Plot loss against offered rate for the 25 December adapter comparison."""
import argparse
import csv
from pathlib import Path

SYSTEMS = (('xpm-redirect', 'XPM redirect', '#0072b2', 'o'), ('xpm-classifier', 'XPM classifier', '#009e73', 's'),
           ('adapter-fused', 'Fused adapter', '#d55e00', '^'), ('adapter-dedicated', 'Dedicated adapter', '#aa4499', 'x'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trials', type=Path, required=True, help='confirmation-trials.csv')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    import matplotlib
    matplotlib.use('Agg')
    matplotlib.rcParams['pdf.fonttype'] = 42
    import matplotlib.pyplot as plt
    with args.trials.open() as stream:
        rows = [row for row in csv.DictReader(stream) if row['family'] == 'adapter']
    figure, axes = plt.subplots(1, 4, figsize=(7.0, 2.2), sharey=True, layout='constrained')
    for size, axis in zip((64, 128, 1024, 1518), axes):
        for variant, label, color, marker in SYSTEMS:
            points = [row for row in rows if row['variant'] == variant and int(row['frame_bytes']) == size]
            axis.scatter([float(row['offered_mpps']) for row in points], [float(row['loss_pct']) for row in points],
                         s=11, marker=marker, color=color, alpha=.6, linewidths=.8, label=label)
        axis.axhline(.1, color='gray', linewidth=.8, linestyle='--')
        axis.set_yscale('symlog', linthresh=.01)
        axis.set(ylim=(-.001, 110), title=f'{size} B', yticks=[0, .01, .1, 1, 10, 100])
        axis.set_yticklabels(['0', '0.01', '0.1', '1', '10', '100'])
        axis.minorticks_off()
        axis.tick_params(labelsize=8)
        axis.title.set_fontsize(9)
        axis.grid(alpha=.2)
    axes[0].set_ylabel('Loss (%)', fontsize=9)
    figure.supxlabel('Offered rate (Mpps)', fontsize=9)
    handles, labels = axes[0].get_legend_handles_labels()
    figure.legend(handles, labels, loc='outside upper center', ncols=4, frameon=False, fontsize=8, markerscale=1.4)
    figure.savefig(args.out, metadata={'CreationDate': None})


if __name__ == '__main__':
    main()
