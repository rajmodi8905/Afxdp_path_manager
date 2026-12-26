# SPDX-License-Identifier: BSD-3-Clause
"""Bounded PDR searches with confirmations interleaved across conditions."""
import math
from statistics import median

from run_hardware_reference import BoundedSeries, compact_search, ndr

ndr.SOURCE_ERRORS.add('collector window differs from generator interval by more than 1%')


def confirm(series, size, conditions, seeds, rng, label):
    """Search each condition, then interleave five 30 s trials per candidate.

    conditions maps a name to (variant, environment).
    """
    def trial(name, rate, seconds, phase, repeat):
        variant, environment = conditions[name]
        return series.point(variant, size, rate, seconds, f'{name}-{phase}', repeat, environment)

    wire = math.floor(1e11 / ((size + 20) * 8))
    order = list(conditions)
    rng.shuffle(order)
    surveys, rates = {}, {}
    for name in order:
        surveys[name] = compact_search.search(
            lambda rate: ndr.survey_majority(lambda repeat: trial(name, rate, 5, 'survey', repeat), .1),
            seeds[name], wire, .1)
        if surveys[name]['passing_pps'] is not None:
            rates[name] = max(1000, int(.98 * surveys[name]['passing_pps']))
    attempts, confirmed = {name: [] for name in order}, {}
    for iteration in range(3):
        waiting = [name for name in order if name in rates and name not in confirmed]
        if not waiting:
            break
        groups = {name: [] for name in waiting}
        for repeat in range(1, 6):
            rng.shuffle(waiting)
            for name in waiting:
                try:
                    groups[name].append(trial(name, rates[name], 30, f'confirm{iteration}', repeat))
                except ndr.SourceCensored:
                    continue
        for name, group in groups.items():
            passing = sum(ndr.loss_pass(row, .1) for row in group)
            attempts[name].append({'rate_pps': rates[name], 'valid_trials': len(group),
                                   'passing_trials': passing, 'records': group})
            if passing == 5:
                confirmed[name] = {'offered_mpps': median(row['offered_mpps'] for row in group),
                                   'delivered_mpps': median(row['rx_mpps'] for row in group)}
            else:
                rates[name] = max(1000, int(rates[name] * (.90 if len(group) == 5 else .80)))
    result = {'frame_bytes': size, 'surveys': surveys, 'attempts': attempts, 'confirmed': confirmed}
    ndr.save(series.output / f'{label}-{size}.json', result)
    return result
