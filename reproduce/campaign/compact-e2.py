#!/usr/bin/env python3
"""Finish only the remaining size in the frozen E2 campaign."""
import importlib.util
import math
import os
from pathlib import Path
import random
import statistics
import sys

root = Path(os.environ['XPM_HARNESS'])
sys.path.insert(0, str(root / 'reproduce/campaign'))
import run_e2 as e2
ndr = e2.ndr
ndr.SOURCE_ERRORS.add('collector window differs from generator interval by more than 1%')
module = importlib.util.spec_from_file_location('compact_search', Path(__file__).with_name('compact-search.py'))
compact_search = importlib.util.module_from_spec(module)
module.loader.exec_module(compact_search)


class CompactComparison(e2.Comparison):
    def run_size(self, size, plans):
        if all(f'{kind}/{size}' in self.state['cases'] for kind in e2.PROFILES):
            return
        if any(f'{kind}/{size}' in self.state['cases'] for kind in e2.PROFILES):
            raise RuntimeError('Unexpected partially recorded frame size')
        ndr.save(self.base / 'compact-protocol.json', {
            'frame_size_remaining': size, 'max_new_survey_rates': 5, 'target_resolution': .05,
            'long_repetitions_per_rate': 5, 'max_confirmation_rates': 3,
            'distinct_sessions': 1, 'source_censoring': 'do not count rejected trials as passing',
            'wrapper_sha256': ndr.digest(Path(__file__).resolve()),
            'search_sha256': ndr.digest(Path(__file__).with_name('compact-search.py'))})
        rng = random.Random(212019 + size + 1000 * getattr(self.args, 'session', 0))
        order = list(e2.PROFILES)
        rng.shuffle(order)
        rates, surveys = {}, {}
        for kind in order:
            plan = self.active_plan = plans[kind]
            previous = {}
            for row in self.state['points']:
                identity = row['identity']
                if len(identity) != 8 or identity[0] != kind or identity[3] != size or identity[6] != 'survey' or row['classification'] != 'valid':
                    continue
                previous.setdefault(identity[4], []).append(ndr.loss_pass(row['result'], .1))
            known = {rate: values.count(True) >= 2 for rate, values in previous.items()
                     if values.count(True) >= 2 or values.count(False) >= 2}
            seed = round(e2.SEEDS[kind][e2.SIZES.index(size)] * 1e6)
            cap = math.floor(1e11 / ((size + 20) * 8))
            survey = compact_search.search(lambda rate: self.survey(plan['variant'], size, rate, .1), seed, cap, .1, known=known)
            surveys[kind] = survey
            if survey['passing_pps'] is not None:
                rates[kind] = max(1000, int(.98 * survey['passing_pps']))
        finished = {}
        trials = {kind: [] for kind in e2.PROFILES}
        for attempt in range(3):
            active = [kind for kind in order if kind in rates and kind not in finished]
            if not active:
                break
            groups = {kind: [] for kind in active}
            observed = {kind: [] for kind in active}
            for rep in range(1, 6):
                rng.shuffle(active)
                for kind in active:
                    plan = self.active_plan = plans[kind]
                    row = self.point(plan['variant'], size, rates[kind], 30, f'compact-pdr-{attempt}', rep)
                    observed[kind].append(row)
                    if row['classification'] == 'valid':
                        groups[kind].append(row)
            for kind, group in groups.items():
                passing = sum(ndr.loss_pass(r['result'], .1) for r in group)
                trials[kind].append({'rate_pps': rates[kind], 'records': [r['relative'] for r in observed[kind]],
                                     'valid_trials': len(group), 'passing_trials': passing, 'passed': passing == 5})
                if passing == 5:
                    finished[kind] = {'plan': plans[kind], 'frame_size': size,
                        'pdr': {'rate_pps': rates[kind], 'records': [r['relative'] for r in group], 'survey': surveys[kind],
                                'attempts': trials[kind], 'actual_offered_pps_median': statistics.median(r['result']['offered_mpps'] * 1e6 for r in group)}}
                elif rates[kind] > 1000:
                    rates[kind] = max(1000, int(rates[kind] * (.90 if len(group) == 5 else .80)))
                else:
                    del rates[kind]
        if finished:
            common = round(.5 * min(row['pdr']['actual_offered_pps_median'] for row in finished.values()))
            for row in finished.values():
                row.update(common_load_pps=common, common_load_records=[])
            for rep in range(1, 6):
                rng.shuffle(order)
                for kind in order:
                    if kind not in finished:
                        continue
                    plan = self.active_plan = plans[kind]
                    record = self.point(plan['variant'], size, common, 30, 'compact-common-load', rep)
                    if record['classification'] == 'valid':
                        finished[kind]['common_load_records'].append(record['relative'])
        for kind in order:
            if kind not in finished:
                finished[kind] = {'plan': plans[kind], 'frame_size': size,
                    'pdr': {'rate_pps': None, 'records': [], 'survey': surveys[kind], 'attempts': trials[kind],
                            'reason': 'No five-valid-trial confirmation within the bounded search'},
                    'common_load_records': []}
        self.state['cases'].update({f'{kind}/{size}': row for kind, row in finished.items()})
        self.flush()


if __name__ == '__main__':
    e2.Comparison = CompactComparison
    e2.main()
