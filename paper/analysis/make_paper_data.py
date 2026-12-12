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
    for size in (64, 128, 512, 1024):
        flash = values.get(f'll-flash-{size}')
        if not flash:
            continue
        if values.get(f'll-native-{size}'):  # two native NFs vs FLASH's one NF
            values[f'll-native-vs-flash-{size}'] = f"{float(values[f'll-native-{size}']) / float(flash):.2f}"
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
    for size in (64, 128, 512, 1024):  # latency of the KNI crossing relative to ours, at 50% of each PDR
        for q in ('p50', 'p99'):
            ours, kni = values.get(f'll-o2a-{size}-lat50-{q}'), values.get(f'll-kni-{size}-lat50-{q}')
            if ours and kni:
                put(f'kni-vs-o2a-lat50-{q}-{size}', float(kni) / float(ours), 1)
    for size in (64, 1024):  # ONVM on our manager vs stock ONVM over the AF_XDP PMD, across chain lengths
        ratios = [float(values[f'matched-onvm-{n}-{size}']) / float(values[f'matched-onvm-af-xdp-{n}-{size}'])
                  for n in (1, 2, 3, 4)
                  if values.get(f'matched-onvm-{n}-{size}') and values.get(f'matched-onvm-af-xdp-{n}-{size}')]
        if ratios:
            put(f'matched-onvm-vs-afxdp-min-{size}', min(ratios))
            put(f'matched-onvm-vs-afxdp-max-{size}', max(ratios))
        for kind in ('native', 'onvm', 'mixed-o2a'):
            one, four = values.get(f'chains-{kind}-1-{size}'), values.get(f'chains-{kind}-4-{size}')
            if one and four:
                put(f'chains-{kind}-drop-{size}', 100.0 * (1 - float(four) / float(one)), 0)
    for row in tables.get('matched_survey_peaks', []):
        key = f"matched-{row['kind']}-{row['nfs']}-{row['frame_size']}"
        put(key + '-peak', row['peak_rx_mpps'])
        put(key + '-peakloss', row['peak_loss_pct'], 2)
    for size in (64, 1024):  # one native NF (matched stage) vs FLASH's one NF
        ours, flash = values.get(f'matched-native-1-{size}'), values.get(f'll-flash-{size}')
        if ours and flash:
            values[f'native1-vs-flash-{size}'] = f'{float(ours) / float(flash):.2f}'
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

    def save(fig, name):
        fig.savefig(out / name)
        plt.close(fig)

    def size_axis(ax):
        ax.set_xscale('log', base=2)
        ax.set_xticks([64, 128, 512, 1024], ['64', '128', '512', '1024'])
        ax.set_xlabel('Frame size (bytes, incl. FCS)')

    ll = [r for r in tables.get('loss_load_pdr', []) if r.get('pdr_demonstrated')]
    matched = [r for r in tables.get('matched_pdr', []) if r.get('pdr_demonstrated')]

    # (1) native chain vs vanilla FLASH, PDR by frame size.
    series = [('Ours: native, 2 NFs', [r for r in ll if r['variant'] == 'combined_manager_native_only']),
              ('Ours: native, 1 NF', [r for r in matched if r['kind'] == 'native' and r['nfs'] == 1]),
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

    # (2) ONVM NFs on our manager vs stock OpenNetVM on the same AF_XDP path, by chain length.
    kinds = ('onvm', 'onvm-af-xdp', 'native')
    rows = [r for r in matched if r['kind'] in kinds]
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
    if o2a or kni:
        fig, (ax, bx) = plt.subplots(1, 2, figsize=(6.8, 2.2))
        for i, (label, selected) in enumerate((('Ours: ONVM-to-native crossing', o2a),
                                               ('KNI recirculation crossing', kni))):
            if selected:
                errorbars(ax, selected, 'frame_size', label, marks[i])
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

    # Chain length on our manager (characterization, no baseline).
    rows = [r for r in tables.get('chains_pdr', []) if r.get('pdr_demonstrated')]
    if rows:
        sizes = sorted({r['frame_size'] for r in rows})
        fig, axes = plt.subplots(1, len(sizes), figsize=(3.4 if len(sizes) == 1 else 6.8, 2.2), sharey=True)
        axes = axes if len(sizes) > 1 else [axes]
        for ax, size in zip(axes, sizes):
            for i, kind in enumerate(sorted({r['kind'] for r in rows})):
                selected = [r for r in rows if r['kind'] == kind and r['frame_size'] == size]
                if selected:
                    errorbars(ax, selected, 'nfs', selected[0]['system'], marks[i])
            ax.set_title(f'{size}-byte frames')
            ax.set_xlabel('NFs in chain')
            ax.set_xticks([1, 2, 3, 4])
            ax.set_ylim(bottom=0)
        axes[0].set_ylabel('PDR throughput (Mpps)')
        axes[-1].legend(fontsize=6, frameon=False)
        save(fig, 'fig-chains-pdr.pdf')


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
        tables['matched_survey_peaks'] = survey_peaks(args.base, '04-matched-stock-kernel')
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
