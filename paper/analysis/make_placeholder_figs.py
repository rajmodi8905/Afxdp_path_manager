#!/usr/bin/env python3
"""Draw clearly marked placeholder figures for results not yet measured.

Draft builds only. Each figure is drawn in the style of make_paper_data.py
from the expected values below and carries a large "EXPECTED VALUES" mark, so
it cannot be mistaken for a measurement. make_paper_data.py overwrites a
placeholder with the measured figure once the data exist; a figure that
already exists is never overwritten here unless --force is given.

Sources of the expectations (also listed in common/placeholders.tex):
native 2-NF and O2A 64/128 B: confirmed PDRs in the running campaign's
progress table; KNI: the KNI check run with the same harness; FLASH: earlier
vanilla-FLASH runs, assumed on par; native/ONVM chains: the matched stage.
"""
import argparse
from pathlib import Path

SIZES = [64, 128, 512, 1024]
EXPECTED = {
    'native2': [3.95, 3.39, 3.94, 3.95],
    'native1': ([64, 1024], [4.67, 4.78]),  # matched stage: 64 and 1024 B only
    'flash': [4.55, 4.50, 4.55, 4.60],
    'o2a': [3.65, 3.19, 3.60, 3.60],
    'kni': [0.41, 0.40, 0.40, 0.39],
    'o2a_lat': {'p50': [25, 25, 26, 28], 'p99': [60, 60, 62, 65]},
    'kni_lat': {'p50': [846, 850, 860, 880], 'p99': [1992, 2000, 2020, 2050]},
    'chains': {
        64: {'Ours: native NFs': ([1, 2, 3, 4], [4.67, 4.23, 4.26, 4.21]),
             'Ours: ONVM NFs': ([1, 2, 3, 4], [4.23, 4.21, 4.19, 4.21]),
             'Ours: ONVM-to-native (mixed)': ([2, 3, 4], [3.65, 3.55, 3.50])},
        1024: {'Ours: native NFs': ([1, 2, 3, 4], [4.78, 4.33, 4.34, 4.26]),
               'Ours: ONVM NFs': ([1, 2, 3, 4], [4.32, 4.21, 4.26, 4.19]),
               'Ours: ONVM-to-native (mixed)': ([2, 3, 4], [3.60, 3.50, 3.45])},
    },
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('out', type=Path)
    parser.add_argument('--force', action='store_true')
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    plt.rcParams.update({'font.size': 8, 'figure.dpi': 200, 'savefig.bbox': 'tight',
                         'axes.spines.top': False, 'axes.spines.right': False})
    marks = 'osD^vP*X'

    def wanted(name):
        return args.force or not (args.out / name).exists()

    def mark(fig):
        fig.text(0.5, 0.5, 'EXPECTED VALUES\nnot measured yet', ha='center', va='center',
                 fontsize=20, color='tab:blue', alpha=0.18, rotation=18, weight='bold')

    def save(fig, name):
        mark(fig)
        fig.savefig(args.out / name)
        plt.close(fig)
        # The marker file makes a submission build (\placeholdersfalse) refuse this figure.
        (args.out / (name + '.expected')).write_text('placeholder figure: expected values, not measured
')
        print('placeholder', name)

    def size_axis(ax):
        ax.set_xscale('log', base=2)
        ax.set_xticks(SIZES, [str(s) for s in SIZES])
        ax.set_xlabel('Frame size (bytes, incl. FCS)')

    if wanted('fig-native-flash.pdf'):
        fig, ax = plt.subplots(figsize=(3.4, 2.2))
        for i, (label, key) in enumerate((('Ours: native, 2 NFs', 'native2'),
                                          ('Ours: native, 1 NF', 'native1'),
                                          ('FLASH (vanilla), 1 NF', 'flash'))):
            xs, ys = EXPECTED[key] if isinstance(EXPECTED[key], tuple) else (SIZES, EXPECTED[key])
            ax.plot(xs, ys, marker=marks[i], ms=3.5, lw=1.2, label=label)
        size_axis(ax)
        ax.set_ylabel('PDR throughput (Mpps)')
        ax.set_ylim(bottom=0)
        ax.legend(fontsize=6, frameon=False)
        save(fig, 'fig-native-flash.pdf')

    if wanted('fig-crossing.pdf'):
        fig, (ax, bx) = plt.subplots(1, 2, figsize=(6.8, 2.2))
        for i, (label, key) in enumerate((('Ours: ONVM-to-native crossing', 'o2a'),
                                          ('KNI recirculation crossing', 'kni'))):
            ax.plot(SIZES, EXPECTED[key], marker=marks[i], ms=3.5, lw=1.2, label=label)
        size_axis(ax)
        ax.set_ylabel('PDR throughput (Mpps)')
        ax.set_ylim(bottom=0)
        ax.legend(fontsize=6, frameon=False)
        for i, (who, key) in enumerate((('Ours', 'o2a_lat'), ('KNI', 'kni_lat'))):
            for q, style in (('p50', '-'), ('p99', '--')):
                bx.plot(SIZES, EXPECTED[key][q], style, marker=marks[i], ms=3.5, lw=1.2,
                        color=f'C{i}', label=f'{who} {q}')
        size_axis(bx)
        bx.set_yscale('log')
        bx.set_ylabel('Latency at 50% of PDR ($\\mu$s)')
        bx.legend(fontsize=6, frameon=False, ncol=2)
        fig.subplots_adjust(wspace=0.4)
        save(fig, 'fig-crossing.pdf')

    if wanted('fig-chains-pdr.pdf'):
        fig, axes = plt.subplots(1, 2, figsize=(6.8, 2.2), sharey=True)
        for ax, size in zip(axes, (64, 1024)):
            for i, (label, (xs, ys)) in enumerate(EXPECTED['chains'][size].items()):
                ax.plot(xs, ys, marker=marks[i], ms=3.5, lw=1.2, label=label)
            ax.set_title(f'{size}-byte frames')
            ax.set_xlabel('NFs in chain')
            ax.set_xticks([1, 2, 3, 4])
            ax.set_ylim(bottom=0)
        axes[0].set_ylabel('PDR throughput (Mpps)')
        axes[-1].legend(fontsize=6, frameon=False)
        save(fig, 'fig-chains-pdr.pdf')


if __name__ == '__main__':
    main()
