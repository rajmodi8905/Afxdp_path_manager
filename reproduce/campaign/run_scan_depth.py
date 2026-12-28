#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""The cost sweep of run_nf_cost.py with a real NF: how deep does the scanner read?

The chain is the unmodified upstream payload_scan and nf_router, then two native
flow monitors, at 1518 B. payload_scan calls strstr(), which stops at the first
NUL. The traffic places that NUL, so the NF and its binary stay the same at every
depth. Transfer, same-build copying and both adapters are saturated at every
depth, interleaved, with the redirect-only program. All four are then confirmed
at the smallest depth. A quarter of the flows carries the signature and is
dropped by the scanner, so the crossing sees three quarters of the packets.
Outcomes are registered in reproduce/inputs/scan-depth-predictions.json.
"""
import argparse
import os
from pathlib import Path
import random
import signal
from statistics import median
import sys

from interleaved import confirm, ndr
from paths import HARNESS, hardware_lock
from run_adapter_workload import conditions
from run_same_program import Repeating

sys.path.insert(0, str(HARNESS / 'bench/baselines/onvm_native_adapter'))
import build_record

SIZE, FULL = 1518, 1518 - 4 - 42
DEPTHS = (64, 256, 512, 1024, FULL)
OFFERED_PPS = 4_600_000


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('output', 'inputs', 'profile', 'baseline', 'implementation', 'manager', 'predictions'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--repetitions', type=int, default=3)
    parser.add_argument('--qualify-only', action='store_true')
    args = parser.parse_args()
    os.sched_setaffinity(0, {0})
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, ndr.stop)
    evidence = build_record.verify(args.baseline)
    systems = conditions(args.implementation, args.manager, args.baseline, 'nf_router')
    rng = random.Random('scan-depth')
    with hardware_lock():
        run = Repeating(args.output, args.inputs, args.profile, {
            'experiment': 'scan-depth', 'frame_bytes': SIZE, 'depths': DEPTHS, 'offered_pps': OFFERED_PPS, 'seconds': 10,
            'repetitions': args.repetitions, 'adapter_build': evidence, 'systems': systems,
            'predictions_sha256': ndr.digest(args.predictions)})
        run.freeze(args.predictions, args.manager, Path(evidence['nf']), Path(__file__).resolve(),
                   *(Path(entry['path']) for entry in evidence['upstream_nfs'].values()),
                   *(HARNESS / f'examples/upstream/{name}/build/{name}' for name in ('payload_scan', 'nf_router')))

        def at_depth(depth):
            return {name: (variant, environment | {'BENCH_E5_SCAN_BYTES': str(depth)})
                    for name, (variant, environment) in systems.items()}

        for depth in (DEPTHS[0], DEPTHS[-1]):
            for name, (variant, environment) in at_depth(depth).items():
                result = run.point(variant, SIZE, 100_000, 5, f'{name}-qualification-d{depth}', 1, environment)
                if not ndr.loss_pass(result, .1):
                    raise RuntimeError(f'{name} failed qualification at a scan depth of {depth}')
        if args.qualify_only:
            return
        rows = []
        for repeat in range(1, args.repetitions + 1):
            trials = [(name, depth) for name in systems for depth in DEPTHS]
            rng.shuffle(trials)
            for name, depth in trials:
                variant, environment = at_depth(depth)[name]
                try:
                    result = run.point(variant, SIZE, OFFERED_PPS, 10, f'{name}-d{depth}', repeat, environment)
                except ndr.SourceCensored:
                    continue
                rows.append({'system': name, 'scan_bytes': depth, 'repeat': repeat, 'path': run.rows[-1]['path'],
                             **{key: result[key] for key in ('offered_mpps', 'rx_mpps', 'loss_pct')}})
                ndr.save(args.output / 'trials.json', rows)
        # Offered rates include the filtered quarter of the flows.
        seeds = {name: int(1e6 * median(row['rx_mpps'] for row in rows
                                        if row['system'] == name and row['scan_bytes'] == DEPTHS[0]) / .75) for name in systems}
        confirm(run, SIZE, at_depth(DEPTHS[0]), seeds, rng, 'pdr')


if __name__ == '__main__':
    main()
