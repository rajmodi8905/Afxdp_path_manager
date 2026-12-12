#!/usr/bin/env python3
"""Build the paper's tables and figures from a campaign's raw point records.

Every number is recomputed from the per-run point.json files that each case
references. Throughput and latency are reported as the median of the five
independent confirmation/latency runs together with their minimum-maximum
range. For n = 5 independent runs, [min, max] contains the population median
with probability 1 - 2 * 0.5**5 = 93.75%; we label it as a range, never as a
95% interval.

usage: make_paper_data.py CAMPAIGN_BASE OUTPUT_DIR [--copy-gains CSV]
"""
import argparse
import csv
import json
import statistics
from pathlib import Path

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


def load(base, relatives):
    records = []
    for relative in relatives:
        point = json.loads((base / relative / 'point.json').read_text())
        if not point.get('correctness_pass') or not point.get('cleanup_verified') or point.get('errors'):
            raise SystemExit(f'{relative}: point is not a valid measurement')
        records.append(point)
    return records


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


def loss_load(base):
    stage = base / '01-loss-load'
    state = json.loads((stage / 'campaign-status.json').read_text())
    pdr, latency = [], []
    for case in state['cases'].values():
        variant, size = case['variant'], case['frame_size']
        if case['pdr']['rate_pps'] is None:
            pdr.append(dict(variant=variant, system=SYSTEMS[variant], frame_size=size, pdr_demonstrated=False))
            continue
        row = dict(variant=variant, system=SYSTEMS[variant], frame_size=size, pdr_demonstrated=True,
                   pdr_offered_pps=case['pdr']['rate_pps'])
        row.update(summary(load(stage, case['pdr']['records'])))
        pdr.append(row)
        for fraction, relatives in sorted(case.get('latency', {}).items()):
            lat = dict(variant=variant, system=SYSTEMS[variant], frame_size=size,
                       load_fraction_of_pdr=float(fraction))
            lat.update(summary(load(stage, relatives)))
            latency.append(lat)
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
        row = dict(common, pdr_demonstrated=True, pdr_offered_pps=case['pdr']['rate_pps'])
        row.update(summary(load(stage, case['pdr']['records'])))
        pdr.append(row)
        if case.get('latency'):
            lat = dict(common, load_fraction_of_pdr=case.get('latency_fraction_of_pdr', 0.5))
            lat.update(summary(load(stage, case['latency'])))
            latency.append(lat)
    return pdr, latency


def macros(out, tables):
    """generated/results.tex: one \\res{key} per number the paper quotes, from the same rows."""
    values = {}

    def put(key, value, digits=2):
        values[key] = f'{value:.{digits}f}'

    for row in tables.get('loss_load_pdr', []):
        if row.get('pdr_demonstrated'):
            put(f"ll-{SHORT[row['variant']]}-{row['frame_size']}", row['rx_mpps'])
    for row in tables.get('loss_load_latency', []):
        pct = round(row['load_fraction_of_pdr'] * 100)
        for q in ('p50', 'p99'):
            if f'latency_{q}_us' in row:
                put(f"ll-{SHORT[row['variant']]}-{row['frame_size']}-lat{pct}-{q}", row[f'latency_{q}_us'], 1)
    for size in (64, 128, 512, 1024):
        if f'll-o2a-{size}' in values:
            values[f'o2a-pdr-{size}'] = values[f'll-o2a-{size}']
            if f'll-kni-{size}' in values:
                put(f'o2a-vs-kni-{size}', float(values[f'll-o2a-{size}']) / float(values[f'll-kni-{size}']), 1)
            for q in ('p50', 'p99'):
                if f'll-o2a-{size}-lat50-{q}' in values:
                    values[f'o2a-lat50-{q}-{size}'] = values[f'll-o2a-{size}-lat50-{q}']
    for table, prefix in (('matched_pdr', 'matched'), ('chains_pdr', 'chains')):
        for row in tables.get(table, []):
            if row.get('pdr_demonstrated'):
                put(f"{prefix}-{row['kind']}-{row['nfs']}-{row['frame_size']}", row['rx_mpps'])
    for key in [k for k in values if k.startswith('matched-onvm-af-xdp-')]:
        tail = key[len('matched-onvm-af-xdp-'):]
        for kind in ('onvm', 'native'):
            ours = values.get(f'matched-{kind}-{tail}')
            if ours:
                values[f'matched-{kind}-vs-afxdp-{tail}'] = f'{float(ours) / float(values[key]):.2f}$\\times$'
        stock = values.get(f'matched-stock-onvm-{tail}')
        if stock and values.get(f'matched-onvm-{tail}'):
            values[f'matched-onvm-vs-stock-{tail}'] = f"{float(values[f'matched-onvm-{tail}']) / float(stock):.2f}$\\times$"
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

    def errorbars(ax, rows, x, label, marker):
        rows = sorted(rows, key=lambda r: r[x])
        xs = [r[x] for r in rows]
        ys = [r['rx_mpps'] for r in rows]
        lo = [r['rx_mpps'] - r['rx_mpps_min'] for r in rows]
        hi = [r['rx_mpps_max'] - r['rx_mpps'] for r in rows]
        ax.errorbar(xs, ys, yerr=[lo, hi], marker=marker, ms=3.5, lw=1.2, capsize=2, label=label)

    if 'loss_load_pdr' in tables:
        rows = [r for r in tables['loss_load_pdr'] if r.get('pdr_demonstrated')]
        fig, ax = plt.subplots(figsize=(3.4, 2.4))
        for i, variant in enumerate(SYSTEMS):
            selected = [r for r in rows if r['variant'] == variant]
            if selected:
                errorbars(ax, selected, 'frame_size', SYSTEMS[variant], marks[i % len(marks)])
        ax.set_xscale('log', base=2)
        ax.set_xticks([64, 128, 512, 1024], ['64', '128', '512', '1024'])
        ax.set_xlabel('Frame size (bytes, incl. FCS)')
        ax.set_ylabel('PDR throughput (Mpps)')
        ax.legend(fontsize=5.5, frameon=False, ncol=1)
        fig.savefig(out / 'fig-pdr-by-size.pdf')
        plt.close(fig)
    for name, key in (('chains', 'chains_pdr'), ('matched', 'matched_pdr')):
        if key not in tables:
            continue
        rows = [r for r in tables[key] if r.get('pdr_demonstrated')]
        sizes = sorted({r['frame_size'] for r in rows})
        fig, axes = plt.subplots(1, len(sizes), figsize=(3.4 if len(sizes) == 1 else 6.8, 2.3), sharey=True)
        axes = axes if len(sizes) > 1 else [axes]
        for ax, size in zip(axes, sizes):
            for i, kind in enumerate(sorted({r['kind'] for r in rows})):
                selected = [r for r in rows if r['kind'] == kind and r['frame_size'] == size]
                if selected:
                    errorbars(ax, selected, 'nfs', selected[0]['system'], marks[i % len(marks)])
            ax.set_title(f'{size}-byte frames')
            ax.set_xlabel('NFs in chain')
            ax.set_xticks([1, 2, 3, 4])
        axes[0].set_ylabel('PDR throughput (Mpps)')
        axes[-1].legend(fontsize=6, frameon=False)
        fig.savefig(out / f'fig-{name}-pdr.pdf')
        plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--no-figures', action='store_true')
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    tables = {}
    if (args.base / '01-loss-load/campaign-status.json').exists():
        tables['loss_load_pdr'], tables['loss_load_latency'] = loss_load(args.base)
    if (args.base / '02-chain-length/campaign-status.json').exists():
        tables['chains_pdr'], tables['chains_latency'] = staged(
            args.base, '02-chain-length', {'native': 'Ours: native NFs', 'onvm': 'Ours: ONVM NFs',
                                          'mixed-o2a': 'Ours: mixed chain (O2A crossing)'})
    if (args.base / '04-matched-stock-kernel/campaign-status.json').exists():
        tables['matched_pdr'], tables['matched_latency'] = staged(args.base, '04-matched-stock-kernel', MATCHED)
    for name, rows in tables.items():
        write_csv(args.out / f'{name}.csv', rows)
    (args.out / 'interval-method.txt').write_text(
        'Each value is the median of five independent runs; error bars and _min/_max columns are the\n'
        'minimum-maximum range of those runs (93.75% coverage of the median under independence).\n')
    count = macros(args.out, tables)
    if not args.no_figures:
        figures(args.out, tables)
    print({name: len(rows) for name, rows in tables.items()}, 'macros', count)


if __name__ == '__main__':
    main()
