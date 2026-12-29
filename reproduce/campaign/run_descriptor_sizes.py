#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Overloaded rate at frame sizes on both sides of the mlx5 driver's packing steps.

Every trial offers 4.3 Mpps for 10 s, as the size trials of run_copy_states.py did,
and keeps the driver's transmit counters. The fused adapter runs at 224 and 232 bytes
too, because the steps should belong to the driver and not to XPM. The registered
outcomes are in reproduce/inputs/descriptor-size-predictions.json, and
score_descriptor_sizes.py checks them. With --plan blocks it takes 30 s per trial and other
sizes, for descriptor-block-predictions.json and score_descriptor_blocks.py.
"""
import argparse
import atexit
import csv
import os
from pathlib import Path
import random
import signal
import sys

from interleaved import ndr
from paths import HARNESS, hardware_lock
from run_egress_inline import FLAG, REDIRECT, egress, read_flag, set_flag
from run_followup import VARIANT
from run_same_program import Repeating

sys.path.insert(0, str(HARNESS / 'bench/baselines/onvm_native_adapter'))
import build_record

OFFERED_PPS = 4_300_000
PLANS = {'sizes': (10, {'xpm-redirect': (128, 144, 176, 208, 224, 232, 240, 256, 1024), 'adapter-fused': (224, 232, 1024)}),
         # descriptor-block-predictions.json: descriptors of 12 blocks at 136, 168 and 236 bytes, 13 or 14 at the others
         'blocks': (30, {'xpm-redirect': (120, 136, 168, 200, 216, 236, 248, 1024), 'adapter-fused': (200, 236, 248, 1024)})}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('output', 'inputs', 'profile', 'baseline', 'implementation', 'predictions'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--plan', choices=PLANS, default='sizes')
    parser.add_argument('--repetitions', type=int, default=3)
    parser.add_argument('--qualify-only', action='store_true')
    args = parser.parse_args()
    os.sched_setaffinity(0, {0})
    seconds, wanted = PLANS[args.plan]
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, ndr.stop)
    evidence = build_record.verify(args.baseline)
    systems = {'xpm-redirect': (VARIANT, REDIRECT | {'BENCH_IMPLEMENTATION_ROOT': str(args.implementation),
                                                     'BENCH_REQUIRE_ZERO_COPY_AUDIT': '1'}),
               'adapter-fused': ('onvm_native_adapter_fused', {
                   'BENCH_IMPLEMENTATION_ROOT': str(HARNESS), 'ONVM_AFXDP_BUILD_ROOT': str(args.baseline),
                   'BENCH_ONVM_AFXDP_PMD': 'fixed', 'BENCH_REQUIRE_ZERO_COPY_AUDIT': '0'})}
    with hardware_lock():
        run = Repeating(args.output, args.inputs, args.profile, {
            'experiment': 'descriptor-sizes', 'flag': FLAG, 'plan': args.plan, 'sizes': wanted, 'offered_pps': OFFERED_PPS, 'seconds': seconds,
            'repetitions': args.repetitions, 'adapter_build': evidence, 'predictions_sha256': ndr.digest(args.predictions)})
        run.freeze(args.predictions, Path(evidence['nf']), Path(__file__).resolve())
        ports = [run.config['DUT_AF_XDP'], run.config['DUT_DPDK']]
        original = {name: read_flag(name) for name in ports}
        atexit.register(lambda: [set_flag([name], value) for name, value in original.items()])
        set_flag(ports, 'on')
        for name, (variant, environment) in systems.items():
            if not ndr.loss_pass(run.point(variant, 232, 100_000, 5, f'{name}-qualification', 1, environment), .1):
                raise RuntimeError(f'{name} failed qualification')
        if args.qualify_only:
            return
        rows, rng = [], random.Random(f'descriptor-{args.plan}')
        for repeat in range(1, args.repetitions + 1):
            trials = [(name, size) for name, sizes in wanted.items() for size in sizes]
            rng.shuffle(trials)
            for name, size in trials:
                if any(read_flag(port) != 'on' for port in ports):
                    raise RuntimeError('Driver flag changed outside this experiment')
                variant, environment = systems[name]
                try:
                    result = run.point(variant, size, OFFERED_PPS, seconds, f'{name}-saturated', repeat, environment)
                except ndr.SourceCensored:
                    continue
                path = run.rows[-1]['path']
                rows.append({'part': 'sizes', 'system': name, 'frame_bytes': size, 'flag': 'on', 'repeat': repeat, 'seconds': seconds,
                             **{key: result[key] for key in ('offered_mpps', 'rx_mpps', 'loss_pct')}, **egress(path), 'path': Path(path).name})
                ndr.save(args.output / 'trials.json', rows)
                with (args.output / 'trials.csv').open('w', newline='') as stream:
                    writer = csv.DictWriter(stream, list(rows[0]), lineterminator='\n')
                    writer.writeheader()
                    writer.writerows(rows)


if __name__ == '__main__':
    main()
