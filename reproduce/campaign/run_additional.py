#!/usr/bin/env python3
"""One-NF matched comparisons and randomized copy/transfer confirmations."""
import argparse
import math
import os
from pathlib import Path
import random
import statistics
import sys

root = Path(os.environ.get('XPM_HARNESS', Path(__file__).resolve().parents[2]))
sys.path[:0] = [str(root / 'reproduce/campaign'), str(root / 'reproduce'), str(root / 'bench/review')]
import ndrpdr as ndr


def matched(output, sdk, generator, session):
    import matched_baselines as mb
    from paths import hardware_lock
    all_plans = mb.selected_plans
    mb.selected_plans = lambda kinds: [p for p in all_plans(kinds) if p['length'] == 1]

    class OneNF(mb.Matched):
        def prepare(self):
            manifest = super().prepare()
            manifest['protocol'].update(session=session, qualifications='One NF, 64 and 1024 B, both systems: 100 kpps, zero loss',
                order='Randomized survey order, interleaved five-run PDR confirmations and common-load latency',
                search='Repeated short surveys; five valid 30 s confirmation trials; marginal group retried at same rate')
            ndr.save(self.manifest_path, manifest)
            return manifest

        def run(self):
            rng = random.Random(20261225 + session)
            plans = self.manifest['protocol']['plans']
            sizes = [64, 1024]
            rng.shuffle(sizes)
            for size in sizes:
                for plan in plans:
                    self.active_plan = plan
                    row = self.point(plan['variant'], size, 100000, 5, 'qualification', 1)
                    if row['classification'] != 'valid' or not ndr.loss_pass(row['result'], 0):
                        raise RuntimeError('One-NF qualification failed')
                order = list(plans)
                rng.shuffle(order)
                rates, surveys = {}, {}
                for plan in order:
                    self.active_plan = plan
                    kind = plan['kind']
                    survey = ndr.search(lambda rate: self.survey(plan['variant'], size, rate, .1),
                                        4000000, math.floor(1e11 / ((size + 20) * 8)), .1)
                    if survey['passing_pps'] is None:
                        raise RuntimeError(f'No passing one-NF survey for {kind}, {size} B')
                    surveys[kind] = survey
                    rates[kind] = max(1000, int(.98 * survey['passing_pps']))
                confirmed, repeated = {}, set()
                attempts = {plan['kind']: [] for plan in plans}
                for attempt in range(32):
                    active = [plan for plan in order if plan['kind'] not in confirmed]
                    if not active:
                        break
                    groups = {plan['kind']: [] for plan in active}
                    observed = {plan['kind']: [] for plan in active}
                    for rep in range(1, 6):
                        rng.shuffle(active)
                        for plan in active:
                            self.active_plan = plan
                            kind = plan['kind']
                            def measure(retry):
                                return self.point(plan['variant'], size, rates[kind], 30, f'pdr-{attempt}-try{retry}', rep)
                            record, tried = ndr.confirmation_trial(measure)
                            observed[kind].extend(tried)
                            if record is not None:
                                groups[kind].append(record)
                    for plan in active:
                        kind = plan['kind']; group = groups[kind]; rate = rates[kind]
                        passing = sum(ndr.loss_pass(row['result'], .1) for row in group)
                        attempts[kind].append({'rate_pps': rate, 'valid_trials': len(group), 'passing_trials': passing,
                                               'records': [row['relative'] for row in observed[kind]]})
                        if passing == 5:
                            confirmed[kind] = {'plan': plan, 'frame_size': size, 'pdr': {
                                'rate_pps': rate, 'survey': surveys[kind], 'attempts': attempts[kind],
                                'records': [row['relative'] for row in group], 'actual_offered_pps_median':
                                1e6 * statistics.median(row['result']['offered_mpps'] for row in group),
                                'delivered_mpps_median': statistics.median(row['result']['rx_mpps'] for row in group)}}
                        elif ndr.marginal_confirmation(group, .1) and (kind, rate) not in repeated:
                            repeated.add((kind, rate))
                        else:
                            rates[kind] = max(1000, int(rate * (.95 if len(group) == 5 else .8)))
                if len(confirmed) != len(plans):
                    raise RuntimeError(f'Incomplete one-NF confirmation at {size} B')
                common = round(.5 * min(row['pdr']['actual_offered_pps_median'] for row in confirmed.values()))
                for row in confirmed.values():
                    row.update(common_load_pps=common, latency=[])
                for rep in range(1, 6):
                    rng.shuffle(order)
                    for plan in order:
                        self.active_plan = plan
                        row = self.point(plan['variant'], size, common, 30, 'common-load', rep)
                        if row['classification'] != 'valid':
                            raise RuntimeError('One-NF common-load point censored')
                        confirmed[plan['kind']]['latency'].append(row['relative'])
                self.state['cases'].update({f'{kind}/1/{size}': row for kind, row in confirmed.items()})
                self.flush()
            self.state.update(status='complete', current=None, completed_utc=ndr.now())
            self.flush()

    args = argparse.Namespace(output=output, generator=generator, baseline=root / 'bench/.build/onvm_af_xdp',
                              implementation_sdk=sdk, kinds=['onvm', 'stock-onvm'], qualify_only=False)
    os.sched_setaffinity(0, {0})
    with hardware_lock():
        campaign = OneNF(args)
        try:
            campaign.run()
        except Exception as exc:
            campaign.state.update(status='stopped', error=str(exc))
            campaign.flush()
            raise


def copy_transfer(output, inputs, profile, session):
    from run_followup import Series, handoff, VARIANT
    from paths import hardware_lock
    rng = random.Random(20261225 + session)
    with hardware_lock():
        run = Series(output, inputs, profile, {'experiment': 'copy-transfer', 'session': session,
                     'one_queue': True, 'sizes': [64, 128, 256, 512, 1518], 'seed': 20261225 + session})
        sizes = [64, 128, 256, 512, 1518]
        rng.shuffle(sizes)
        for size in sizes:
            modes = ['copy', 'transfer']
            rng.shuffle(modes)
            surveys, rates, attempts, confirmed = {}, {}, {mode: [] for mode in modes}, {}
            for mode in modes:
                def survey(rate):
                    return ndr.survey_majority(lambda rep: run.point(VARIANT, size, rate, 5,
                        f'{mode}-survey', rep, handoff(mode)), .1)
                surveys[mode] = ndr.search(survey, 3_000_000, math.floor(1e11 / ((size + 20) * 8)), .1)
                low = surveys[mode]['passing_pps']
                if low is None:
                    raise RuntimeError(f'No passing survey for {mode}, {size} B')
                rates[mode] = max(1000, int(.98 * low))
            same_rate_repeated = {mode: False for mode in modes}
            for iteration in range(32):
                waiting = [mode for mode in modes if mode not in confirmed]
                groups = {mode: [] for mode in waiting}
                for rep in range(1, 6):
                    rng.shuffle(waiting)
                    for mode in waiting:
                        for retry in range(3):
                            try:
                                point = run.point(VARIANT, size, rates[mode], 30,
                                    f'{mode}-confirm{iteration}-try{retry}', rep, handoff(mode))
                            except ndr.SourceCensored:
                                continue
                            groups[mode].append(point)
                            break
                for mode, group in groups.items():
                    passing = sum(ndr.loss_pass(p, .1) for p in group)
                    attempts[mode].append({'rate_pps': rates[mode], 'valid_trials': len(group),
                                           'passing_trials': passing, 'records': group})
                    if passing == 5:
                        confirmed[mode] = {'offered_pps': round(1e6 * statistics.median(p['offered_mpps'] for p in group)),
                                           'delivered_mpps': statistics.median(p['rx_mpps'] for p in group),
                                           'survey': surveys[mode], 'attempts': attempts[mode]}
                    elif len(group) == 5 and passing >= 3 and not same_rate_repeated[mode]:
                        same_rate_repeated[mode] = True
                    else:
                        rates[mode] = max(1000, int(rates[mode] * (.95 if len(group) == 5 else .8)))
                        same_rate_repeated[mode] = False
                if len(confirmed) == len(modes):
                    break
            if len(confirmed) != len(modes):
                raise RuntimeError(f'No five-run copy/transfer confirmation for {size} B')
            ndr.save(output / f'copy-transfer-{size}-pdr.json', confirmed)
            rate = round(.6 * min(value['offered_pps'] for value in confirmed.values()))
            for rep in range(1, 6):
                rng.shuffle(modes)
                for mode in modes:
                    run.point(VARIANT, size, rate, 30, f'{mode}-common', rep, handoff(mode))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('task', choices=['matched', 'copy'])
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--sdk', type=Path, required=True)
    parser.add_argument('--inputs', type=Path, required=True)
    parser.add_argument('--session', type=int, required=True)
    args = parser.parse_args()
    if args.task == 'matched':
        matched(args.output, args.sdk, args.inputs / 'bench_capacitygen', args.session)
    else:
        os.sched_setaffinity(0, {0})
        copy_transfer(args.output, args.inputs, root / 'bench/results/p5-deployment/inputs/paired.env', args.session)


if __name__ == '__main__':
    main()
