#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""One-NF FLASH and XPM native forwarding, interleaved in one session."""
import argparse
import os
from pathlib import Path
import random
import signal
import sys

from interleaved import BoundedSeries, confirm, ndr
from paths import HARNESS, hardware_lock

sys.path.insert(0, str(HARNESS / 'bench/review'))
from matched_baselines import point_environment
from matched_plan import plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('output', 'inputs', 'profile', 'flash', 'implementation'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--sizes', type=int, nargs='+', default=[64, 1024])
    parser.add_argument('--qualify-only', action='store_true')
    args = parser.parse_args()
    os.sched_setaffinity(0, {0})
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, ndr.stop)
    native = point_environment(plan('native', 1), args.inputs, args.implementation, args.implementation)
    native = {key: value for key, value in native.items()
              if key.startswith('BENCH_') and key not in ('BENCH_CONFIG', 'BENCH_CAPACITY_GENERATOR')}
    conditions = {
        'xpm-native': ('combined_manager_native_only', native),
        'flash': ('flash_vanilla', {'FLASH_BUILD_ROOT': str(args.flash), 'BENCH_FLASH_SINGLE_QUEUE_IRQ_CPU': '31',
                                    'BENCH_REQUIRE_ZERO_COPY_AUDIT': '0'}),
    }
    rng = random.Random(20261227)
    sizes = list(args.sizes)
    rng.shuffle(sizes)
    with hardware_lock():
        run = BoundedSeries(args.output, args.inputs, args.profile, {
            'experiment': 'flash-native-one-nf', 'sizes': sizes, 'one_queue': True, 'pdr_loss_pct': .1})
        run.freeze(args.flash / 'current/examples/l2fwd/l2fwd', args.flash / 'current/monitor/monitor',
                   args.flash / 'build-manifest.json', Path(__file__).resolve())
        for name, (variant, environment) in conditions.items():
            for size in (64, 1024):
                # FLASH leaves one frame unreturned in these short trials, also in
                # the December 12-13 campaign, so apply the confirmation limit.
                if not ndr.loss_pass(run.point(variant, size, 100_000, 5, f'{name}-qualification', 1, environment), .1):
                    raise RuntimeError(f'{name} failed low-load qualification at {size} B')
        if args.qualify_only:
            return
        for size in sizes:
            confirm(run, size, conditions, dict.fromkeys(conditions, 3_500_000), rng, 'pdr')


if __name__ == '__main__':
    main()
