#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Two-state model of the mlx5 transmit copy path, scored on saturated trials.

A trial is saturated when it loses more than 5% of its packets. Three cells set
the model: the 1024-byte rate of each XDP program, and the 256-byte redirect
rate, which gives the time per transmit descriptor while the driver copies.
Every other cell is a check. The model was written after the trials were
acquired, so these checks are unused data, not predictions made in advance.
score_descriptor_blocks.py scores the predictions that were registered first.
At 128, 192 and 256 bytes full descriptors have 13 to 15 blocks, so one time is enough here.
"""
import argparse
import csv
from pathlib import Path
from statistics import mean, median

import score_descriptor_blocks as blocks
import score_descriptor_sizes as descriptors

SATURATED_LOSS_PCT = 5
POOL_FRAMES = 32768  # AFXDP_SLICE_B_FRAMES, the home pool of the receiving port
COPY_LIMIT = 256
CALIBRATION = {('redirect', 1024), ('redirect', 256), ('classifier', 1024)}
PROGRAMS = {'xpm-redirect': 'redirect', 'xpm-classifier': 'classifier', 'transfer': 'classifier'}
ADAPTERS = ('xpm-redirect', 'xpm-classifier', 'adapter-fused', 'adapter-dedicated')


def lines(size):
    return -(-size // 64)


def load(trials, inline):
    """Delivered Mpps of the saturated trials, for each cell and for each adapter-session variant."""
    cells, disabled, variants = {}, {}, {}
    with trials.open() as stream:
        for row in csv.DictReader(stream):
            if float(row['loss_pct']) <= SATURATED_LOSS_PCT:
                continue
            size, rate = int(row['frame_bytes']), float(row['delivered_mpps'])
            if row['variant'] in PROGRAMS:
                cells.setdefault((PROGRAMS[row['variant']], size), []).append(rate)
            if row['family'] == 'adapter':
                variants.setdefault((row['variant'], size), []).append(rate)
    with inline.open() as stream:
        for row in csv.DictReader(stream):
            if row['system'] != 'xpm-redirect' or row['loss_pct'] == '' or float(row['loss_pct']) <= SATURATED_LOSS_PCT:
                continue
            target = cells if row['flag'] == 'on' else disabled
            target.setdefault(('redirect', int(row['frame_bytes'])), []).append(float(row['rx_mpps']))
    return cells, disabled, variants


def confirmed(trials, inline):
    """Highest confirmed redirect-only rate at each size of the two sessions, for both settings of the driver flag."""
    groups = {}
    with trials.open() as stream:
        for row in csv.DictReader(stream):
            if row['variant'] == 'xpm-redirect' and row['phase'] == 'confirmation':
                key = 'on', int(row['frame_bytes']), row['family'], int(row['target_pps'])
                groups.setdefault(key, []).append((float(row['loss_pct']), float(row['delivered_mpps'])))
    with inline.open() as stream:
        for row in csv.DictReader(stream):
            if row['system'] == 'xpm-redirect' and row['phase'].startswith('confirm') and row['loss_pct'] != '':
                key = row['flag'], int(row['frame_bytes']), 'inline', int(row['target_pps'])
                groups.setdefault(key, []).append((float(row['loss_pct']), float(row['rx_mpps'])))
    rates = {}
    for (flag, size, session, _), group in groups.items():
        last = group[-5:]
        if len(last) == 5 and all(loss <= .1 for loss, _ in last):
            rate = median(value for _, value in last)
            rates[flag, size, session] = max(rate, rates.get((flag, size, session), 0))
    return rates


def fit(rates):
    fast = {program: rates[program, 1024] for program in ('redirect', 'classifier')}
    return fast, descriptors.frames_per_descriptor(256) / rates['redirect', 256]


def predict(model, program, size):
    fast, per_descriptor = model
    if size > COPY_LIMIT:
        return fast[program]
    return min(fast[program], descriptors.frames_per_descriptor(size) / per_descriptor)


def backlog(points, inline, model, values):
    """Where packets wait: rate times p99 RTT against one home pool, and send-queue-full events."""
    products, misses = {}, {}
    with points.open() as stream:
        for row in csv.DictReader(stream):
            if row['family'] == 'model' and row['frame_bytes'] == '192' and (row['phase'] == 'pdr' or float(row['loss_pct']) > SATURATED_LOSS_PCT):
                misses.setdefault((row['variant'], row['phase']), []).append(float(row['cache_misses_per_packet']))
            if row['family'] == 'model' and row['p99_us'] and float(row['loss_pct']) > SATURATED_LOSS_PCT:
                key = 'slow' if int(row['frame_bytes']) <= COPY_LIMIT else 'fast'
                products.setdefault(key, []).append((float(row['delivered_mpps']) * float(row['p99_us']), float(row['p99_us']) / 1000,
                                                     float(row['offered_mpps']), int(row['frame_bytes'])))
    slow, quick = products['slow'], products['fast']
    assert {size for *_, size in slow} == {192}
    full = {'on': [], 'off': []}
    with inline.open() as stream:
        for row in csv.DictReader(stream):
            if row['system'] == 'xpm-redirect' and float(row['loss_pct'] or 0) > SATURATED_LOSS_PCT:
                full[row['flag']].append((int(row['frame_bytes']), 100 * int(row['full']) / int(row['xmit'])))
    large = [share for size, share in full['on'] if size in (192, 256)]
    small = [share for size, share in full['on'] if size == 128]
    assert max(share for _, share in full['off']) == 0
    print('rate x p99, copying:', [round(x) for x, *_ in slow], 'not copying:', [round(x) for x, *_ in quick], 'pool', POOL_FRAMES)
    print('send queue full per 100 frames sent, copying 192/256:', [round(x, 1) for x in large], '128:', [round(x, 2) for x in small])
    extra = [median(misses[name, 'survey']) - median(misses[name, 'pdr']) for name in ('xpm-redirect', 'xpm-classifier')]
    print('extra cache misses per packet, overloaded against confirmed trials at 192 B:', [round(x, 1) for x in extra])
    fast, per_descriptor = model
    values |= {
        'extra-misses-min': f'{min(extra):.1f}', 'extra-misses-max': f'{max(extra):.1f}',
        'pool-trials': str(len(slow)), 'pool-min': f'{100 * min(x for x, *_ in slow) / POOL_FRAMES - 100:.1f}',
        'pool-max': f'{100 * max(x for x, *_ in slow) / POOL_FRAMES - 100:.1f}',
        'pool-p99-min': f'{min(x[1] for x in slow):.1f}', 'pool-p99-max': f'{max(x[1] for x in slow):.1f}',
        'pool-load-min': f'{min(x[2] for x in slow):.2f}', 'pool-load-max': f'{max(x[2] for x in slow):.2f}',
        'pool-fast-share': f'{100 * max(x for x, *_ in quick) / POOL_FRAMES:.0f}', 'pool-fast-p99-max': f'{max(x[1] for x in quick):.1f}',
        'full-min': f'{min(large):.0f}', 'full-max': f'{max(large):.0f}', 'full-128-max': f'{max(small):.1f}',
        **{f'shared-core-{s}': f"{1 / (1 / fast['classifier'] - 1 / fast['redirect'] + per_descriptor / descriptors.frames_per_descriptor(s)):.2f}" for s in (192, 256)}}


def plot(path, cells, disabled, model, sources):
    import matplotlib
    matplotlib.use('Agg')
    matplotlib.rcParams['pdf.fonttype'] = 42
    import matplotlib.pyplot as plt
    figure, (axis, tested) = plt.subplots(1, 2, figsize=(5.5, 1.75), layout='constrained', width_ratios=(1, 1.05))
    sizes = sorted({size for _, size in cells})
    steps = [s for s in range(64, 1519) if s <= 257 or s in sizes]
    for program, color, marker in (('redirect', '#0072b2', 'o'), ('classifier', '#009e73', 's')):
        axis.plot(steps, [predict(model, program, s) for s in steps], color=color, linewidth=1.1, zorder=1)
        for used in (True, False):
            chosen = [s for s in sizes if (program, s) in cells and ((program, s) in CALIBRATION) == used]
            # The programs coincide while the driver copies, so separate their markers slightly.
            shift = {'redirect': .96, 'classifier': 1.04}[program]
            axis.scatter([s * shift if 128 <= s <= COPY_LIMIT else s for s in chosen],
                         [median(cells[program, s]) for s in chosen], s=18, marker=marker, zorder=3,
                         facecolor=color if used else 'white', edgecolor=color, linewidth=1)
    chosen = sorted(size for _, size in disabled)
    axis.scatter(chosen, [median(disabled['redirect', s]) for s in chosen], s=20, marker='x', color='#555555', linewidth=1.1, zorder=3)
    axis.annotate('redirect', (620, model[0]['redirect']), xytext=(0, 4), textcoords='offset points', fontsize=7, ha='center')
    axis.annotate('classifier', (700, model[0]['classifier']), xytext=(0, -9), textcoords='offset points', fontsize=7, ha='center')
    axis.annotate('copying disabled', (192, 4.05), xytext=(0, 5), textcoords='offset points', fontsize=7, ha='center')
    axis.set_xscale('log', base=2)
    axis.set_xticks([64, 128, 256, 512, 1024], ['64', '128', '256', '512', '1024'])
    axis.minorticks_off()
    axis.set(ylim=(0, 5), yticks=range(6))
    axis.set_ylabel('Delivered (Mpps)')

    # Right: the rate while the driver copies, against the two descriptor times fixed before the last trials.
    grid = [s / 4 for s in range(4 * 116, 4 * 256 + 1)]
    tested.plot(grid, [blocks.predicted(s) for s in grid], color='#333333', linewidth=1, zorder=1)
    for rows, face in ((sources['known'], '#0072b2'), (sources['tested'], 'white')):
        found = descriptors.medians(rows)
        tested.scatter(list(found), [value['rate_mpps'] for value in found.values()], s=20, marker='o', zorder=3,
                       facecolor=face, edgecolor='#0072b2', linewidth=1.1)
    found = descriptors.medians(sources['adapter'])
    tested.scatter(list(found), [value['rate_mpps'] for value in found.values()], s=24, marker='+', color='#d55e00', linewidth=1.2, zorder=4)
    tested.set(ylim=(1.2, 3.8), yticks=(1.5, 2, 2.5, 3, 3.5), xlim=(114, 260), xticks=(128, 160, 192, 224, 256))
    tested.set_ylabel('While copying (Mpps)')
    for one in (axis, tested):
        one.set_xlabel('Frame size (B)')
        one.tick_params(labelsize=7.5)
        one.xaxis.label.set_fontsize(8)
        one.yaxis.label.set_fontsize(8)
        one.grid(alpha=.2)
        for side in ('top', 'right'):
            one.spines[side].set_visible(False)
    figure.savefig(path, metadata={'CreationDate': None})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trials', type=Path, required=True, help='confirmation-trials.csv')
    parser.add_argument('--inline', type=Path, required=True, help='egress-inline-trials.csv')
    parser.add_argument('--references', type=Path, required=True, help='hardware-reference-points.csv')
    parser.add_argument('--single-kind', type=Path, required=True, help='review3-reference-trials.csv')
    parser.add_argument('--points', type=Path, required=True, help='compact-review-points.csv')
    parser.add_argument('--ingress', type=Path, required=True, help='ingress-figure.csv')
    parser.add_argument('--tex', type=Path)
    parser.add_argument('--copy-states', type=Path, help='december28-copy-states.csv, for the figure')
    parser.add_argument('--descriptors', type=Path, nargs=2, help='december29-descriptor-sizes.csv and -blocks.csv, for the figure')
    parser.add_argument('--figure', type=Path)
    args = parser.parse_args()
    cells, disabled, variants = load(args.trials, args.inline)
    rates = {cell: median(values) for cell, values in cells.items()}
    model = fit(rates)
    fast, per_descriptor = model
    print(f'fast {fast}  copying: {per_descriptor:.3f} us per descriptor')
    errors = {}
    for (program, size), rate in sorted(rates.items()):
        value = predict(model, program, size)
        held = (program, size) not in CALIBRATION
        if held:
            errors[program, size] = (100 * (value / rate - 1), 100 * (fast[program] / rate - 1))
        print(f"{program:10} {size:5} B  n={len(cells[program, size]):2}  delivered {rate:.3f}  model {value:.3f}"
              f"  {100 * (value / rate - 1):+5.1f}%  constant {100 * (fast[program] / rate - 1):+6.1f}%{'' if held else '  (calibration)'}")
    small = [cell for cell in errors if cell[1] <= COPY_LIMIT]
    summary = {
        'model-max': max(abs(e[0]) for e in errors.values()), 'model-mean': mean(abs(e[0]) for e in errors.values()),
        'constant-max': max(abs(e[1]) for e in errors.values()), 'constant-mean': mean(abs(e[1]) for e in errors.values()),
        'model-small-mean': mean(abs(errors[c][0]) for c in small), 'constant-small-mean': mean(abs(errors[c][1]) for c in small),
    }
    print({key: round(value, 2) for key, value in summary.items()}, 'held out', len(errors), 'of which small', len(small))
    values = {key: f'{value:.0f}' if value >= 10 else f'{value:.1f}' for key, value in summary.items()}
    values |= {'heldout': str(len(errors)), 'desc-us': f'{per_descriptor:.2f}',
               'copy-tests': str(sum(predict(model, *c) < fast[c[0]] for c in errors)),
               'capacity-64': f'{descriptors.frames_per_descriptor(64) / per_descriptor:.1f}', 'trials': str(sum(map(len, cells.values())))}
    values |= {f'fast-{program}': f'{rate:.2f}' for program, rate in fast.items()}
    values |= {f'{program}-{size}': f'{rate:.2f}' for (program, size), rate in rates.items()}
    values |= {f'disabled-{size}': f'{median(v):.2f}' for (_, size), v in disabled.items()}
    values['fast-state-256'] = f"{median(disabled['redirect', 256]) / rates['redirect', 256]:.1f}"
    # Capacity lost to copying: the redirect program against the same size with copying disabled,
    # and the classifier, which has no such trials, against its own rate at 1024 B.
    lost = {s: 100 * (1 - rates['redirect', s] / median(disabled['redirect', s])) for s in (128, 192, 256)}
    values |= {'loss-of-capacity': f'{max(lost.values()):.0f}', 'loss-of-capacity-128': f'{lost[128]:.0f}'}
    values |= {f'loss-classifier-{s}': f"{100 * (1 - rates['classifier', s] / fast['classifier']):.0f}" for s in (192, 256)}
    wide = [rates['redirect', s] for s in (64, 384, 768, 1024, 1518)]
    values |= {'wide-min': f'{min(wide):.2f}', 'wide-max': f'{max(wide):.2f}'}
    for variant in ADAPTERS:
        for size in (64, 128, 1024, 1518):
            group = variants.get((variant, size))
            values[f'session-{variant}-{size}'] = f'{median(group):.2f}' if group else r'\textemdash{}'
    for name, sizes in (('fused', (64, 1024, 1518)), ('dedicated', (64, 1024, 1518))):
        lead = [100 * (median(variants['xpm-redirect', s]) / median(variants[f'adapter-{name}', s]) - 1) for s in sizes]
        values |= {f'lead-{name}-min': f'{min(lead):.0f}', f'lead-{name}-max': f'{max(lead):.0f}'}
        print(name, 'saturated lead %', [round(x, 1) for x in lead], 'trials per cell',
              [(len(variants['xpm-redirect', s]), len(variants[f'adapter-{name}', s])) for s in sizes])
    ratios = {}
    for (flag, size, session), rate in sorted(confirmed(args.trials, args.inline).items()):
        ceiling = rates['redirect', size] if flag == 'on' else median(disabled['redirect', size])
        ratios[flag, size, session] = 100 * rate / ceiling
        print(f'confirmed {flag:3} {size:5} B {session:8} {rate:.3f} Mpps = {100 * rate / ceiling:.0f}% of the saturated rate')
    default = [value for key, value in ratios.items() if key[0] == 'on']
    values |= {'ratio-min': f'{min(default):.0f}', 'ratio-max': f'{max(default):.0f}', 'ratio-count': str(len(default))}
    bare = {}
    with args.references.open() as stream:
        for row in csv.DictReader(stream):
            if row['variant'] == 'xdpsock_l2fwd' and row['loss_pct'] and float(row['loss_pct']) > SATURATED_LOSS_PCT:
                bare.setdefault(int(row['frame_bytes']), []).append(float(row['delivered_mpps']))
    gaps = {size: 100 * (1 - rates['redirect', size] / median(bare[size])) for size in (64, 1024, 1518)}
    print('below saturated xdpsock %', {s: round(g, 1) for s, g in gaps.items()}, {s: len(v) for s, v in bare.items()})
    values |= {'bare-gap-min': f'{min(gaps.values()):.0f}', 'bare-gap-max': f'{max(gaps.values()):.0f}',
               'bare-min': f'{min(median(bare[s]) for s in gaps):.2f}', 'bare-max': f'{max(median(bare[s]) for s in gaps):.2f}'}
    backlog(args.points, args.inline, model, values)
    with args.trials.open() as stream:
        copied = [float(row['delivered_mpps']) for row in csv.DictReader(stream) if (row['family'], row['variant'], row['frame_bytes']) ==
                  ('copy', 'copy', '1518') and row['classification'] == 'valid' and float(row['loss_pct'] or 0) > SATURATED_LOSS_PCT]
    with args.ingress.open() as stream:
        december = [float(row['offered_pps']) * (1 - float(row['steady_loss_pct']) / 100) / 1e6 for row in csv.DictReader(stream)
                    if row['frame_size_fcs_bytes'] in ('64', '1024') and float(row['steady_loss_pct']) > SATURATED_LOSS_PCT]
    with args.trials.open() as stream:
        handoff = {}
        for row in csv.DictReader(stream):
            if (row['family'], row['variant']) == ('copy', 'copy') and float(row['loss_pct'] or 0) > SATURATED_LOSS_PCT:
                handoff.setdefault(int(row['frame_bytes']), []).append(float(row['delivered_mpps']))
    excess = {s: 100 * (median(v) / predict(model, 'classifier', s) - 1) for s, v in handoff.items() if s != 1518}
    print('copying handoff, left out of the model:', {s: len(v) for s, v in handoff.items()}, 'against the model %', {s: round(x, 1) for s, x in excess.items()})
    values |= {'handoff-trials': str(sum(map(len, handoff.values()))), 'handoff-excess': f'{max(map(abs, excess.values())):.0f}'}
    with args.ingress.open() as stream:
        older = sorted((float(row['offered_pps']) * (1 - float(row['steady_loss_pct']) / 100) / 1e6, float(row['steady_loss_pct']))
                    for row in csv.DictReader(stream) if row['frame_size_fcs_bytes'] == '128' and float(row['steady_loss_pct']) > SATURATED_LOSS_PCT)
    above = [rate for rate, _ in older if rate > predict(model, 'classifier', 128)]
    print('overloaded 128-byte trials on 12-13 December', older, 'model', predict(model, 'classifier', 128))
    assert (len(older), len(above)) == (4, 2)
    values |= {'old-128': f'{above[-1]:.2f}', 'old-128-second': f'{above[0]:.2f}', 'model-128': f'{descriptors.frames_per_descriptor(128) / per_descriptor:.2f}',
               'copy-breakeven-ns': f'{round(1000 / max(copied), -1):.0f}'}
    print('saturated copying crossing at 1518 B', copied, ' classifier on 12-13 December', [round(x, 3) for x in december])
    values |= {'crossing-line-ns': f'{1000 / min(copied) / lines(1518):.0f}', 'classifier-old-min': f'{min(december):.2f}',
               'classifier-old-max': f'{max(december):.2f}', 'program-gain': f"{100 * (fast['redirect'] / fast['classifier'] - 1):.0f}"}
    single = {}
    with args.single_kind.open() as stream:
        for row in csv.DictReader(stream):
            if row['stage'] in ('onvm-pmd-4nf', 'xdpsock-128') and float(row['loss_pct'] or 0) > SATURATED_LOSS_PCT:
                single.setdefault((row['system'], int(row['frame_bytes'])), []).append(float(row['delivered_mpps']))
    behind = {s: 100 * (1 - rates['redirect', s] / median(single['onvm-af-xdp', s])) for s in (64, 1024)}
    print('below saturated four-NF ONVM over AF_XDP %', {s: round(g, 1) for s, g in behind.items()},
          {key: len(v) for key, v in single.items()})
    values |= {'onvm-xdp-min': f"{min(median(single['onvm-af-xdp', s]) for s in behind):.1f}", 'onvm-gap': f'{max(behind.values()):.0f}',
               'xdpsock-128-min': f"{min(single['xdpsock-128', 128]):.2f}", 'xdpsock-128-max': f"{max(single['xdpsock-128', 128]):.2f}"}
    assert f'{min(behind.values()):.0f}' == values['onvm-gap']
    # The dedicated adapter also runs four forwarding processes over the repaired PMD, but across two ports.
    layout = [100 * (1 - median(variants['adapter-dedicated', s]) / median(single['onvm-af-xdp', s])) for s in behind]
    own = [100 * (1 - rates['classifier', s] / median(single['onvm', s])) for s in behind]
    print('two-port layout against one port %: adapter', [round(x, 1) for x in layout], 'classifier', [round(x, 1) for x in own])
    assert len({f'{x:.0f}' for x in layout}) == 1
    values |= {'layout-adapter': f'{layout[0]:.0f}', 'layout-xpm-min': f'{min(own):.0f}', 'layout-xpm-max': f'{max(own):.0f}'}
    if args.tex:
        text = ['% Generated by copy_path_model.py.']
        text += [rf'\expandafter\def\csname res@sat-{key}\endcsname{{{value}}}' for key, value in sorted(values.items())]
        args.tex.write_text('\n'.join(text) + '\n')
    if args.figure:
        first, last = args.descriptors
        plot(args.figure, cells, disabled, model, {
            'known': descriptors.sizes(args.copy_states) + descriptors.sizes(first), 'tested': descriptors.sizes(last),
            'adapter': descriptors.sizes(last, 'adapter-fused')})


if __name__ == '__main__':
    main()
