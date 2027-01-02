#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Generate the macros of the experiments of 28 December from december28-trials.csv.

(-wNS follows the size for added work, and -dBYTES for a scan depth.)
d28-EXPERIMENT-SYSTEM-SIZE[-wNS]-pdr, -pdr-min, -pdr-max   the five confirmed trials
d28-EXPERIMENT-SYSTEM-SIZE[-wNS]-sat, -sat-min, -sat-max   trials that lose more than 5%
d28-EXPERIMENT-SYSTEM-SIZE[-wNS]-load, -load-min, -load-max   trials at the fixed high rate of a sweep, whatever they lose
d28-EXPERIMENT-SYSTEM-SIZE-over-OTHER-pdr, -sat, -load     signed difference in percent
A system without a confirmed rate gets a dash, never an unconfirmed number.
"""
import argparse
import csv
from pathlib import Path
from statistics import geometric_mean, median

from score_nf_cost import load, score

SHORT = {'same-program-onvm-1nf': 'onvm1', 'same-program-onvm-4nf': 'onvm4', 'same-program-native-1nf': 'native1',
         # The second session of 29 December, in another random order.
         'same-program-onvm-1nf-s2': 'onvm1b', 'same-program-onvm-4nf-s2': 'onvm4b', 'same-program-native-1nf-s2': 'native1b',
         'local-irq': 'irq', 'xpm-layout': 'lay', 'xpm-layout-rest': 'lay', 'xpm-layout-sizes': 'lay', 'adapter-layout': 'alay', 'layout-session-2': 'lay2', 'classifier-layout': 'clay', 'best-layouts': 'best', 'program-cost': 'prog', 'nf-cost': 'nf', 'scan-depth': 'scan', 'real-chain-nf_router': 'route', 'real-chain-aes_encrypt': 'aes',
         'real-chain-aes-64': 'aes', 'capacity-by-cost': 'capw', 'capacity-by-size': 'caps'}
# Every ordered comparison the text may use, so that no lead is worked out by hand.
AGAINST = {'onvm1': ('onvm-af-xdp', 'xpm-classifier'), 'onvm4': ('onvm-af-xdp', 'xpm-classifier'), 'native1': ('flash', 'xpm-classifier'),
           'prog': ('adapter-dedicated', 'adapter-fused', 'xpm-classifier'), 'nf': ('copy', 'adapter-dedicated', 'adapter-fused'),
           'scan': ('xpm-copy', 'adapter-dedicated', 'adapter-fused'),
           'route': ('xpm-copy', 'adapter-dedicated', 'adapter-fused'), 'aes': ('adapter-dedicated', 'adapter-fused'),
           'capw': ('copy', 'adapter-dedicated', 'adapter-fused'), 'caps': ('copy', 'adapter-dedicated', 'adapter-fused')}
AGAINST |= {name + 'b': AGAINST[name] for name in ('onvm1', 'onvm4', 'native1')}
# Every system once with the shared interrupt core remote from the NIC and once on its node.
AGAINST['lay'] = 'dedicated-local', 'fused-local'
AGAINST['lay2'] = AGAINST['lay']
AGAINST['clay'] = *AGAINST['lay'], 'xpm-redirect'
AGAINST['alay'] = 'dedicated-best', 'fused-best'
AGAINST['best'] = 'copy', 'adapter-dedicated', 'adapter-fused'
AGAINST['irq'] = tuple(f'{system}-{place}' for system in ('xpm', 'dedicated', 'fused') for place in ('remote', 'local'))
SATURATED_LOSS, LOSS_LIMIT = 5, .1
STOPPED = .1  # Mpps. An overloaded chain below this has nearly stopped.
# Two 64-byte searches of 29 December were cut off, by a full /run and by a crash of ONVM. adapter-layout has the complete one.
CUT_OFF = {('xpm-layout', 64), ('xpm-layout-rest', 64)}


def joined(rows):
    """Session 2 in two parts. A false alarm of the route audit ended it at 512 B, and the rule fixed before
    the second part is that the complete new search at 512 B counts. The CSV keeps the trials of the first one."""
    first, rest = 'layout-session-2', 'layout-session-2-rest'
    again = {row['frame_bytes'] for row in rows if row['experiment'] == rest and not row['phase'].startswith('qualification')}
    return [dict(row, experiment=first) if row['experiment'] == rest else row for row in rows
            if not (row['experiment'] == first and row['frame_bytes'] in again and not row['phase'].startswith('qualification'))]


def macros(rows):
    groups, systems, common = {}, set(), {}
    for row in rows:
        name = SHORT.get(row['experiment'])
        if name is None or row['phase'].startswith('qualification'):
            continue
        setting = f"-w{row['added_ns']}" if int(row['added_ns'] or 0) else f"-d{row['scan_bytes']}" if row['scan_bytes'] else ''
        key = name, row['system'], int(row['frame_bytes']), setting
        systems.add(key)
        rate = float(row['delivered_mpps'])
        if row['confirmed_group'] == '1' and (row['experiment'], int(row['frame_bytes'])) not in CUT_OFF:
            groups.setdefault((*key, 'pdr'), []).append(rate)
        if float(row['loss_pct']) > SATURATED_LOSS:
            groups.setdefault((*key, 'sat'), []).append(rate)
        if row['phase'] == 'saturated':
            groups.setdefault((*key, 'load'), []).append(rate)
        if row['phase'] == 'common-load':
            for field, column in (('p50', 'p50_us'), ('p99', 'p99_us'), ('cycles', 'cycles_per_packet'), ('misses', 'cache_misses_per_packet')):
                if row[column]:
                    common.setdefault((*key, field), []).append(float(row[column]))
    values = {}

    def label(name, system, size, setting):
        return f'd28-{name}-{system}-{size}{setting}'
    for key in systems:
        for kind in ('pdr', 'sat', 'load'):
            found, text = groups.get((*key, kind)), label(*key) + '-' + kind
            if kind == 'pdr' and found and len(found) != 5:
                raise ValueError(f'Incomplete confirmation: {key}')
            values[text] = f'{median(found):.3f}' if found else r'\textemdash{}'
            if found:
                values |= {f'{text}-min': f'{min(found):.3f}', f'{text}-max': f'{max(found):.3f}', f'{text}-n': str(len(found))}
        for other in AGAINST[key[0]]:
            for kind in ('pdr', 'sat', 'load'):
                ours, theirs = groups.get((*key, kind)), groups.get((key[0], other, *key[2:], kind))
                if ours and theirs and other != key[1]:
                    change = 100 * (median(ours) / median(theirs) - 1)
                    values[f'{label(*key)}-over-{other}-{kind}'] = f'{change:+.1f}'.replace('-', '$-$')
    for (*key, field), found in common.items():
        values[f'{label(*key)}-common-{field}'] = f'{median(found):.0f}' if median(found) >= 100 else f'{median(found):.1f}'
    # The spread of XPM's confirmed lead over the platform built for each kind of NF.
    for text, experiments, other in (('onvm', ('onvm1', 'onvm4', 'onvm1b', 'onvm4b'), 'onvm-af-xdp'), ('flash', ('native1', 'native1b'), 'flash')):
        for system in ('xpm-redirect', 'xpm-classifier'):
            for kind in ('pdr', 'sat'):
                leads = [100 * (median(found) / median(groups[key[0], other, *key[2:]]) - 1) for key, found in groups.items()
                         if key[0] in experiments and key[1] == system and key[-1] == kind and (key[0], other, *key[2:]) in groups]
                if leads:
                    values |= {f'd28-{text}-lead-{system}-{kind}-min': f'{min(leads):.0f}'.replace('-0', '0').replace('-', '$-$'),
                               f'd28-{text}-lead-{system}-{kind}-max': f'{max(leads):.0f}', f'd28-{text}-lead-{system}-{kind}-cells': str(len(leads))}
    for name, (holds, detail) in score(rows).items():
        values[f'd28-{name}-holds'] = 'held' if holds else 'failed'
        for item, value in detail.items():
            item = '-'.join(map(str, item)) if isinstance(item, tuple) else str(item).replace('_', '-')
            values[f'd28-{name}-{item}'] = str(value).replace('-', '$-$')
    return values


def failing_from(rows, experiment, system, size, work):
    """Lowest tested rate from which on every trial of a system lost more than the limit."""
    trials = {}
    for row in rows:
        if (row['experiment'], row['system'], int(row['frame_bytes']), int(row['added_ns'] or 0)) == (experiment, system, size, work) \
                and not row['phase'].startswith('qualification'):
            trials.setdefault(int(row['target_pps']), []).append(float(row['loss_pct']) > LOSS_LIMIT)
    bound = None
    for rate in sorted(trials, reverse=True):
        if not all(trials[rate]):
            break
        bound = rate
    return bound


def bounds(rows):
    """What the lead of XPM over both adapters is at least, had each adapter passed just below its failing rates."""
    values, least = {}, {}
    cells = {(row['experiment'], int(row['frame_bytes']), int(row['added_ns'] or 0)) for row in rows if row['experiment'].startswith('capacity-by-')}
    for experiment, size, work in cells:
        name = f"d28-{SHORT[experiment]}-adapters-{size}" + (f'-w{work}' if work else '')
        found = {system: [float(row['delivered_mpps']) for row in rows if row['experiment'] == experiment and row['confirmed_group'] == '1'
                          and row['system'] == system and int(row['frame_bytes']) == size and int(row['added_ns'] or 0) == work]
                 for system in ('transfer', 'adapter-dedicated', 'adapter-fused')}
        fail = max(failing_from(rows, experiment, system, size, work) for system in ('adapter-dedicated', 'adapter-fused')) / 1e6
        values[f'{name}-fail'] = f'{fail:.2f}'
        ours = median(found['transfer'])
        leads = [100 * (ours / median(found[system]) - 1) for system in ('adapter-dedicated', 'adapter-fused')]
        if ours > fail:
            least.setdefault(SHORT[experiment], []).append((100 * (ours / fail - 1), min(leads), max(leads)))
    # With added work, some adapter searches stepped down 10% after one or two failed trials. The lead over their first candidate rate:
    first = []
    for work in (200, 400, 600):
        of = [row for row in rows if row['experiment'] == 'capacity-by-cost' and int(row['added_ns'] or 0) == work and row['phase'] == 'confirmation']
        ours = median(float(row['delivered_mpps']) for row in of if row['system'] == 'transfer' and row['confirmed_group'] == '1')
        first += [100 * (1e6 * ours / max(int(row['target_pps']) for row in of if row['system'] == system) - 1) for system in ('adapter-dedicated', 'adapter-fused')]
    values |= {'d28-capw-first-min': f'{min(first):.0f}', 'd28-capw-first-max': f'{max(first):.0f}'}
    for name, found in least.items():
        values |= {f'd28-{name}-least': f'{min(one for one, _, _ in found):.1f}', f'd28-{name}-lead-min': f'{min(one for _, one, _ in found):.0f}',
                   f'd28-{name}-lead-max': f'{max(one for _, _, one in found):.0f}', f'd28-{name}-cells': str(len(found))}
    return values


def limits(rows, demand_ns=33):
    """Loss-limited rates against min(X(0), 1/(33 ns + W)), extra time of the loaded NF, and saturated leads."""
    def rate(experiment, system, size=1518, work=0):
        return median(float(row['delivered_mpps']) for row in rows if row['experiment'] == experiment and row['confirmed_group'] == '1'
                      and row['system'] == system and int(row['frame_bytes']) == size and int(row['added_ns'] or 0) == work)

    def saturated(experiment, system, size=1518, work=0):
        return median(float(row['delivered_mpps']) for row in rows if row['experiment'] == experiment and row['phase'] == 'saturated'
                      and row['system'] == system and int(row['frame_bytes']) == size and int(row['added_ns'] or 0) == work)

    error = [100 * (rate('capacity-by-cost', mode, work=work) / min(rate('capacity-by-size', mode), 1000 / (demand_ns + work)) - 1)
             for mode in ('transfer', 'copy') for work in (200, 400, 600)]
    extra = [1000 / saturated('nf-cost', system, work=work) - work for system in ('adapter-dedicated', 'adapter-fused') for work in (200, 300, 400, 500, 600, 800)]
    ours = [1000 / saturated('nf-cost', 'transfer', work=work) - work for work in (300, 400, 500, 600, 800)]
    leads = [100 * (saturated('program-cost', 'xpm-redirect', size) / max(saturated('program-cost', f'adapter-{kind}', size) for kind in ('dedicated', 'fused')) - 1)
             for size in (64, 1024, 1518)]
    return {'d28-limit-error': f'{max(map(abs, error)):.1f}', 'd28-limit-crossover-ns': f"{1000 / rate('capacity-by-size', 'copy') - demand_ns:.0f}",
            'd28-extra-adapter-min': f'{min(extra):.0f}', 'd28-extra-adapter-max': f'{max(extra):.0f}',
            'd28-extra-transfer-min': f'{min(ours):.0f}', 'd28-extra-transfer-max': f'{max(ours):.0f}',
            'd28-prog-lead-sat-min': f'{min(leads):.0f}', 'd28-prog-lead-sat-max': f'{max(leads):.0f}'}


def layout_choice(rows):
    """Part 1 of run_xpm_layout.py: which worker moves to the remote CPU, by the registered rule."""
    rates = {}
    for row in rows:
        if row['experiment'] == 'xpm-layout' and row['system'].startswith('moved-') and row['phase'] == 'saturated':
            rates.setdefault(row['system'][6:], {}).setdefault(int(row['frame_bytes']), []).append(float(row['delivered_mpps']))
    means = {moved: geometric_mean(map(median, sizes.values())) for moved, sizes in rates.items() if set(sizes) == {64, 1518}}
    if not means:
        return {}
    best = max(means, key=means.get)
    return {'d28-lay-choice': best, 'd28-lay-choice-mean': f'{means[best]:.3f}', 'd28-lay-worst-mean': f'{min(means.values()):.3f}',
            'd28-lay-choice-over-native-2': f"{100 * (means[best] / means['native-2'] - 1):+.1f}".replace('-', '$-$')} | {
        f'd28-lay-mean-{moved}': f'{mean:.3f}' for moved, mean in means.items()}


def adapter_choice(rows):
    """Part 1 of run_adapter_layout.py: how far each adapter's other layouts are below its chosen one."""
    values, worse = {}, []
    for mode in ('dedicated', 'fused'):
        rates = {}
        for row in rows:
            system = row['system']
            if row['experiment'] == 'adapter-layout' and system.startswith(f'{mode}-') and system != f'{mode}-best' and row['phase'] == 'saturated':
                rates.setdefault(system[len(mode) + 1:], {}).setdefault(int(row['frame_bytes']), []).append(float(row['delivered_mpps']))
        means = {name: geometric_mean(map(median, sizes.values())) for name, sizes in rates.items() if set(sizes) == {64, 1518}}
        if not means:
            return {}
        best = max(means, key=means.get)
        worse += [100 * (1 - mean / means[best]) for name, mean in means.items() if name != best]
        values |= {f'd28-alay-{mode}-choice': best} | {f'd28-alay-{mode}-mean-{name}': f'{mean:.3f}' for name, mean in means.items()}
    return values | {'d28-alay-worse-min': f'{min(worse):.0f}', 'd28-alay-worse-max': f'{max(worse):.0f}'}


def second_session(rates):
    """The registered outcomes R1-R4 of layout-session-2, from its rates only."""
    lead = {}
    for kind in ('sat', 'pdr'):
        for size in (64, 512, 1024, 1518):
            found = [rates.get(('layout-session-2', size, system, kind)) for system in range(3)]
            if all(found):
                ours, *theirs = map(median, found)
                lead[kind, size] = 100 * (ours / max(theirs) - 1)
    if not lead:
        return {}

    def holds(kind, sizes, test):
        found = [lead.get((kind, size)) for size in sizes]
        return 'Open' if None in found else 'Held' if all(map(test, found)) else 'Failed'
    return {f'd28-lay2-lead-{size}-{kind}': f'{gap:+.1f}'.replace('-', '$-$') for (kind, size), gap in lead.items()} | {
        'd28-lay2-R1': holds('sat', (64, 512, 1024, 1518), lambda gap: 3 <= gap <= 13), 'd28-lay2-R2': holds('pdr', (1518,), lambda gap: gap >= 0),
        'd28-lay2-R3': holds('pdr', (512, 1024), lambda gap: abs(gap) <= 12), 'd28-lay2-R4': holds('pdr', (64,), lambda gap: gap >= 5)}


def tuned(rows):
    """XPM against the better adapter with every system in the best layout found for it, over all sessions."""
    names = {'xpm-layout': ('xpm-best', 'dedicated-local', 'fused-local'), 'xpm-layout-rest': ('xpm-best', 'dedicated-local', 'fused-local'),
             'xpm-layout-sizes': ('xpm-best', 'dedicated-local', 'fused-local'),
             'layout-session-2': ('xpm-best', 'dedicated-local', 'fused-local'), 'classifier-layout': ('xpm-redirect', 'dedicated-local', 'fused-local'),
             'adapter-layout': ('xpm-best', 'dedicated-best', 'fused-best')}
    rates = {}
    for row in rows:
        if row['experiment'] in names and row['system'] in names[row['experiment']]:
            key = row['experiment'], int(row['frame_bytes']), names[row['experiment']].index(row['system'])
            if row['confirmed_group'] == '1' and key[:2] not in CUT_OFF:
                rates.setdefault((*key, 'pdr'), []).append(float(row['delivered_mpps']))
            if float(row['loss_pct']) > SATURATED_LOSS:
                rates.setdefault((*key, 'sat'), []).append(float(row['delivered_mpps']))
    # A size without a complete search gets a dash.
    values, leads = {f'd28-tuned-{name}-{size}-pdr{session}': r'\textemdash{}' for name in ('xpm', 'dedicated', 'fused') for size in (64, 512, 1024, 1518)
                     for session in ('', '2')}, {}
    for kind in ('pdr', 'sat'):
        for experiment, size in {key[:2] for key in rates if key[-1] == kind}:
            found = [rates.get((experiment, size, system, kind)) for system in range(3)]
            if all(found):
                ours, *theirs = map(median, found)
                leads.setdefault((kind, size), []).append(100 * (ours / max(theirs) - 1))
                # The table shows both sessions. Session 1 is the run in which both adapters were searched, where there is one.
                second = experiment == 'layout-session-2'
                if kind == 'pdr' and experiment != 'classifier-layout' and (second or experiment == 'adapter-layout' or ('adapter-layout', size, 0, 'pdr') not in rates):
                    values |= {f'd28-tuned-{name}-{size}-pdr{"2" if second else ""}': f'{rate:.2f}' for name, rate in zip(('xpm', 'dedicated', 'fused'), (ours, *theirs))}
    for kind in ('pdr', 'sat'):
        groups = {str(size): found for (one, size), found in leads.items() if one == kind}
        groups['large'] = [lead for size, found in groups.items() if size != '64' for lead in found]
        groups['all'] = [lead for size, found in groups.items() if size != 'large' for lead in found]
        for name, found in groups.items():
            if found:
                values |= {f'd28-tuned-lead-{name}-{kind}-min': f'{min(found):.0f}'.replace('-', '$-$'), f'd28-tuned-lead-{name}-{kind}-max': f'{max(found):.0f}'.replace('-', '$-$')}
    # At 64 B the adapters confirm more in the shared layout than in the layout that the saturated rates choose.
    shared = [median(found) for system in ('adapter-dedicated', 'adapter-fused')
              if (found := [float(row['delivered_mpps']) for row in rows if row['experiment'] == 'capacity-by-size' and row['confirmed_group'] == '1'
                            and row['frame_bytes'] == '64' and row['system'] == system])]
    best = [median(rates[key]) for key in rates if key[1:] == (64, 0, 'pdr')]
    if shared and best:
        gaps = [100 * (rate / max(shared) - 1) for rate in best]
        values |= {'d28-tuned-lead-64-shared-min': f'{min(gaps):.0f}'.replace('-', '$-$'), 'd28-tuned-lead-64-shared-max': f'{max(gaps):.0f}'}
    # The rule registered with layout-session-2: a size whose sign changes between sessions counts as equal.
    for (kind, size), found in leads.items():
        order = 'ahead' if min(found) > 0 else 'behind' if max(found) < 0 else 'equal'
        values |= {f'd28-tuned-order-{size}-{kind}': order, f'd28-tuned-sessions-{size}-{kind}': str(len(found))}
    values |= second_session(rates)
    # How far the confirmed rate is behind the better adapter, at the sizes where it is.
    behind = {size: -min(found) for (kind, size), found in leads.items() if kind == 'pdr' and min(found) < 0}
    values |= {f'd28-tuned-behind-{size}': f'{gap:.0f}' for size, gap in behind.items()} | ({'d28-tuned-behind-max': f'{max(behind.values()):.0f}'} if behind else {})
    # A search steps back 10% after a group with one failing trial. This reports the group before the step.
    first = {}
    for row in rows:
        if row['experiment'] in ('xpm-layout-sizes', 'layout-session-2') and row['system'] == 'xpm-best' and row['phase'] == 'confirmation' and row['group'] == '1' and row['state'] == 'valid':
            size = row['frame_bytes'] + ('-session2' if row['experiment'] == 'layout-session-2' else '')
            first.setdefault(size, []).append((float(row['target_pps']) / 1e6, float(row['loss_pct'])))
    for size, trials in first.items():
        values |= {f'd28-tuned-xpm-{size}-first-rate': f'{trials[0][0]:.2f}', f'd28-tuned-xpm-{size}-first-passes': str(sum(loss <= 0.1 for _, loss in trials)), f'd28-tuned-xpm-{size}-first-fails': str(sum(loss > 0.1 for _, loss in trials)),
                   f'd28-tuned-xpm-{size}-first-worst': f'{max(loss for _, loss in trials):.2f}'}
    return values


def classifier_layout(rows):
    """The registered outcomes L1-L4: XPM with the inspecting program in its best layout, both adapters in theirs."""
    found = {}
    for row in rows:
        if row['experiment'] == 'classifier-layout' and not row['phase'].startswith('qualification'):
            key = row['system'], int(row['frame_bytes'])
            if row['confirmed_group'] == '1':
                found.setdefault((*key, 'pdr'), []).append(float(row['delivered_mpps']))
            if row['phase'] == 'saturated':
                found.setdefault((*key, 'load'), []).append(float(row['delivered_mpps']))
    middle, values, lead = {key: median(rates) for key, rates in found.items()}, {}, {}
    for kind in ('load', 'pdr'):
        for size in (64, 1518):
            ours, redirect, *adapters = (middle.get((system, size, kind)) for system in ('xpm-classifier', 'xpm-redirect', 'dedicated-local', 'fused-local'))
            for name, other in (('adapters', max(adapters) if None not in adapters else None), ('redirect', redirect)):
                if ours and other:
                    lead[name, size, kind] = 100 * (ours / other - 1)
                    values[f'd28-clay-over-{name}-{size}-{kind}'] = f'{lead[name, size, kind]:+.1f}'.replace('-', '$-$')
    if not lead:
        return {}

    def holds(name, kind, sizes, test):
        gaps = [lead.get((name, size, kind)) for size in sizes]
        return 'Open' if None in gaps else 'Held' if all(map(test, gaps)) else 'Failed'
    # The first and the last group of each classifier search, to say why it confirms what it does.
    groups = {}
    for row in rows:
        if row['experiment'] == 'classifier-layout' and row['system'] == 'xpm-classifier' and row['phase'] == 'confirmation' and row['state'] == 'valid':
            groups.setdefault(row['frame_bytes'], {}).setdefault(int(row['group']), []).append((float(row['target_pps']) / 1e6, float(row['loss_pct'])))
    for size, found in groups.items():
        for name, trials in (('first', found[min(found)]), ('last', found[max(found)])):
            values |= {f'd28-clay-{size}-{name}-rate': f'{trials[0][0]:.2f}', f'd28-clay-{size}-{name}-fails': str(sum(loss > 0.1 for _, loss in trials)),
                       f'd28-clay-{size}-{name}-worst': f'{max(loss for _, loss in trials):.2f}'}
    return values | {'d28-clay-L1': holds('redirect', 'load', (64, 1518), lambda gap: gap >= -6), 'd28-clay-L2': holds('adapters', 'load', (64, 1518), lambda gap: gap >= 0),
                     'd28-clay-L3': holds('adapters', 'pdr', (1518,), lambda gap: gap >= 0), 'd28-clay-L4': holds('adapters', 'pdr', (64,), lambda gap: gap >= 5)}


def best_layouts(rows):
    """The registered outcomes V1-V4: added work and real NFs with every system in its best core layout."""
    systems = 'transfer', 'copy', 'adapter-dedicated', 'adapter-fused'
    # (frame size, added ns, scanned bytes) -> cell. The 64-byte cell always runs the real NFs.
    cells = {('1518', '0', ''): 'w0', ('1518', '200', ''): 'w200', ('1518', '', '64'): 'd64', ('1518', '', '1472'): 'd1472', ('64', '', ''): 'real64'}
    found = {}
    for row in rows:
        if row['experiment'] == 'best-layouts' and row['state'] == 'valid' and row['system'] in systems:
            cell = cells.get((row['frame_bytes'], row['added_ns'], row['scan_bytes'])) or ('w0' if row['frame_bytes'] == '1518' else 'real64')
            if row['phase'] in ('overload', 'saturated', 'fixed') and row['target_pps'] == '6000000':
                found.setdefault((cell, row['system'], 'load'), []).append(float(row['delivered_mpps']))
            elif row['confirmed_group'] == '1':
                found.setdefault((cell, row['system'], 'pdr'), []).append(float(row['delivered_mpps']))
    middle = {key: median(rates) for key, rates in found.items()}
    first = [row for row in rows if row['experiment'] == 'best-layouts' and row['system'] == 'adapter-dedicated'
             and row['phase'] == 'confirmation' and row['group'] == '1' and row['state'] == 'valid']
    values = {}
    if first:  # the rate that this adapter was first tried at, before the search stepped back 10%
        values = {'d28-bl-d64-dedicated-first-rate': f"{median(float(row['delivered_mpps']) for row in first):.2f}",
                  'd28-bl-d64-dedicated-first-passes': str(sum(float(row['loss_pct']) <= LOSS_LIMIT for row in first))}
    values |= {f'd28-bl-{cell}-{system}-{kind}': f'{rate:.2f}' for (cell, system, kind), rate in middle.items()}

    def lead(cell, kind, others):
        rates = [middle.get((cell, system, kind)) for system in ('transfer', *others)]
        return None if None in rates else 100 * (rates[0] / max(rates[1:]) - 1)

    over_adapters = {cell: lead(cell, 'load', systems[2:]) for cell in ('w0', 'w200', 'd64', 'd1472', 'real64')}
    over_copy = {cell: lead(cell, 'load', systems[1:2]) for cell in over_adapters}
    # Copying nearly stops in most of these cells, so its rate there is no measure of what a copy costs.
    stopped = {cell for cell in over_copy if middle.get((cell, 'copy', 'load'), STOPPED) < STOPPED}
    slow = [rate for cell in stopped for rate in found[cell, 'copy', 'load']]
    values |= {'d28-bl-copy-stopped-trials': str(len(slow)), 'd28-bl-copy-stopped-max': f'{max(slow):.3f}'} if slow else {}
    confirmed = lead('d64', 'pdr', systems[2:])
    for name, leads in (('adapters', over_adapters), ('copy', over_copy)):
        values |= {f'd28-bl-{cell}-over-{name}': f'{gap:.0f}'.replace('-', '$-$') for cell, gap in leads.items()
                   if gap is not None and not (name == 'copy' and cell in stopped)}
    if None not in over_adapters.values():
        verdicts = {'V1': min(over_adapters.values()) >= 0, 'V2': over_copy['w0'] >= 60 and over_copy['d64'] >= 40, 'V3': over_adapters['d1472'] <= 15}
        if confirmed is not None:
            values['d28-bl-d64-pdr-over-adapters'] = f'{confirmed:.0f}'.replace('-', '$-$')
            verdicts['V4'] = confirmed >= 0
        values |= {f'd28-bl-{name}': 'Held' if held else 'Failed' for name, held in verdicts.items()}
        values |= {'d28-bl-adapters-min': f'{min(over_adapters.values()):.0f}'.replace('-', '$-$'), 'd28-bl-adapters-max': f'{max(over_adapters.values()):.0f}'}
    return values


def copy_layout(rows):
    """Exploratory: overloaded copying by core layout and offered rate, and transfer with a slow native NF in the best layout."""
    found = {}
    for row in rows:
        if row['state'] == 'valid' and row['experiment'] == 'copy-layout':
            found.setdefault(f"cl-{row['system'].partition('-')[2]}-{int(row['target_pps']) // 1000}", []).append(float(row['delivered_mpps']))
        elif row['state'] == 'valid' and row['experiment'] == 'slow-nf-layout':
            found.setdefault(f"sl-{row['added_ns']}", []).append(float(row['delivered_mpps']))
    return {f'd28-{name}': f'{median(rates):.{3 if max(rates) < STOPPED else 2}f}' for name, rates in found.items()}


def exclusions(rows):
    """Trials dropped because the generator or the shutdown failed, by system."""
    names = {'transfer': 'xpm', 'copy': 'xpm', 'xpm-redirect': 'xpm', 'xpm-classifier': 'xpm', 'xpm-copy': 'xpm',
             'copy-shared': 'xpm', 'copy-best': 'xpm',
             'adapter-dedicated': 'dedicated', 'adapter-fused': 'fused'}
    # The layout tests name the system first: xpm-local, dedicated-remote, moved-onvm-1 (an XPM worker).
    first = {'xpm': 'xpm', 'moved': 'xpm', 'dedicated': 'dedicated', 'fused': 'fused'}
    dropped = [names.get(row['system']) or first.get(row['system'].partition('-')[0], 'other') for row in rows if row['state'] != 'valid']
    return {'d28-excluded-all': str(len(dropped)), 'd28-trials-all': f'{len(rows):,}'.replace(',', '{,}')} | {
        f'd28-excluded-{name}': str(dropped.count(name)) for name in ('xpm', 'dedicated', 'fused', 'other')}


def one_nf_classifier(rows, earlier):
    """Saturated classifier rate of XPM with one ONVM NF on both later kernels, and of ONVM over AF_XDP."""
    rate = {('163', name): [float(row['delivered_mpps']) for row in rows if row['experiment'].startswith('same-program-onvm-1nf')
                            and row['system'] == system and row['loss_pct'] and float(row['loss_pct']) > SATURATED_LOSS]
            for name, system in (('xpm', 'xpm-classifier'), ('onvm', 'onvm-af-xdp'))}
    rate |= {('149', name): [float(row['delivered_mpps']) for row in earlier if row['stage'] == 'onvm-pmd-1nf'
                             and row['system'] == system and row['loss_pct'] and float(row['loss_pct']) > SATURATED_LOSS]
             for name, system in (('xpm', 'onvm'), ('onvm', 'onvm-af-xdp'))}
    return {f'd28-build{build}-{name}-{end}': f'{pick(found):.1f}' for (build, name), found in rate.items()
            for end, pick in (('min', min), ('max', max))}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--trials', type=Path, required=True, help='CSV written by export_december28.py')
    parser.add_argument('--earlier', type=Path, help='review3-reference-trials.csv, the same chains on build 149')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    rows = joined(load(args.trials))
    with args.trials.open() as stream:
        values = macros(rows) | bounds(rows) | limits(rows) | layout_choice(rows) | adapter_choice(rows) | tuned(rows) | classifier_layout(rows) | best_layouts(rows) | copy_layout(rows) | exclusions(list(csv.DictReader(stream)))
    if args.earlier:
        with args.trials.open() as now, args.earlier.open() as before:
            values |= one_nf_classifier(list(csv.DictReader(now)), list(csv.DictReader(before)))
    args.out.write_text('% Generated from december28-trials.csv.\n' + ''.join(
        f'\\expandafter\\def\\csname res@{key}\\endcsname{{{value}}}\n' for key, value in sorted(values.items())))


if __name__ == '__main__':
    main()
