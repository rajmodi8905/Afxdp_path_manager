#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Recovery of the mlx5 copying state after an overload, and its cost per size.

Each dynamics trial warms up and spends its first two seconds at a lead-in rate,
then continues at a tested rate close to the slow-state capacity X. The receive
counters are sampled every 10 ms. The registered outcomes are in
reproduce/inputs/copy-state-predictions.json, and score_copy_states.py checks them.
"""
import argparse
import atexit
import os
from pathlib import Path
import random
import signal
from statistics import median

from interleaved import ndr
from paths import hardware_lock
from run_egress_inline import FLAG, REDIRECT, egress, read_flag, set_flag
from run_followup import VARIANT
from run_same_program import Repeating

OVERLOAD_PPS = 4_300_000
LEAD_MS, SECONDS = 2000, 10
CALIBRATION, TESTED = (192, 256, 1024), (100, 160, 224, 320)
# frame, driver flag, lead-in, tested rate as a fraction of X
DYNAMICS = [(192, 'on', 'overload', share) for share in (.80, .90, .95, 1.05, 1.10)] + \
           [(192, 'on', 'gentle', share) for share in (1.05, 1.10)] + \
           [(256, 'on', 'overload', share) for share in (.90, 1.10)] + \
           [(192, 'off', 'overload', share) for share in (.90, 1.10)] + \
           [(192, 'off', 'gentle', 1.10)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('output', 'inputs', 'profile', 'generator', 'implementation', 'predictions'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--repetitions', type=int, default=3)
    parser.add_argument('--qualify-only', action='store_true')
    args = parser.parse_args()
    os.sched_setaffinity(0, {0})
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, ndr.stop)
    base = REDIRECT | {'BENCH_IMPLEMENTATION_ROOT': str(args.implementation),
                       'BENCH_CAPACITY_GENERATOR': str(args.generator)}
    rng = random.Random(20261228)
    with hardware_lock():
        run = Repeating(args.output, args.inputs, args.profile, {
            'experiment': 'copy-state-dynamics', 'flag': FLAG, 'calibration': CALIBRATION, 'tested': TESTED,
            'dynamics': DYNAMICS, 'overload_pps': OVERLOAD_PPS, 'lead_ms': LEAD_MS, 'seconds': SECONDS,
            'predictions_sha256': ndr.digest(args.predictions)})
        run.freeze(args.generator, args.predictions, Path(__file__).resolve())
        ports = [run.config['DUT_AF_XDP'], run.config['DUT_DPDK']]
        original = {name: read_flag(name) for name in ports}
        ndr.save(args.output / 'original-flags.json', original)
        atexit.register(lambda: [set_flag([name], value) for name, value in original.items()])
        rows = []

        def measure(part, size, flag, mean, repeat, extra=None, **settings):
            if any(read_flag(port) != flag for port in ports):
                raise RuntimeError('Driver flag changed outside this experiment')
            try:
                result = run.point(VARIANT, size, mean, SECONDS, f'{part}-{flag}', repeat, base | (extra or {}))
            except ndr.SourceCensored:
                return None
            rows.append({'part': part, 'frame_bytes': size, 'flag': flag, 'repeat': repeat, 'mean_pps': mean,
                         'path': run.rows[-1]['path'], 'offered_mpps': result['offered_mpps'],
                         'rx_mpps': result['rx_mpps'], 'loss_pct': result['loss_pct'], **settings,
                         **egress(run.rows[-1]['path'])})
            ndr.save(args.output / 'trials.json', rows)
            return result

        def dynamic(size, flag, lead, share, repeat):
            capacity = slow[size]
            tested = round(share * capacity)
            lead_pps = OVERLOAD_PPS if lead == 'overload' else round(.5 * capacity)
            mean = round((lead_pps * LEAD_MS + tested * (1000 * SECONDS - LEAD_MS)) / (1000 * SECONDS))
            measure('dynamics', size, flag, mean, repeat, {
                'BENCH_RX_SERIES': '1', 'BENCH_RX_SERIES_INTERVAL_MS': '10',
                'BENCH_GEN_LEAD_RATE_PPS': str(lead_pps), 'BENCH_GEN_LEAD_MS': str(LEAD_MS)},
                lead=lead, share=share, lead_pps=lead_pps, tested_pps=tested, slow_pps=capacity)

        set_flag(ports, 'on')
        low = run.point(VARIANT, 256, 100_000, 5, 'qualification', 1, base)
        if not ndr.loss_pass(low, 0):
            raise RuntimeError('Zero-loss qualification failed')
        if args.qualify_only:
            slow = {192: 2_000_000}
            dynamic(192, 'on', 'overload', .90, 1)
            return
        trials = [(size, repeat) for size in CALIBRATION + TESTED for repeat in range(1, args.repetitions + 1)]
        rng.shuffle(trials)
        for size, repeat in trials:
            measure('sizes', size, 'on', OVERLOAD_PPS, repeat)
        slow = {}
        for size in (192, 256):
            rates = [row['rx_mpps'] for row in rows if row['part'] == 'sizes' and row['frame_bytes'] == size]
            slow[size] = round(1e6 * median(rates))
        ndr.save(args.output / 'slow-state-rates.json', slow)
        for repeat in range(1, args.repetitions + 1):
            for flag in rng.sample(('on', 'off'), 2):
                set_flag(ports, flag)
                cases = [case for case in DYNAMICS if case[1] == flag]
                rng.shuffle(cases)
                for size, _, lead, share in cases:
                    dynamic(size, flag, lead, share, repeat)


if __name__ == '__main__':
    main()
