#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Test whether the mlx5 transmit inline copy causes the 192-256 B rate drop.

The driver flag xdp_tx_mpwqe is the only host setting that changes. It is read
back before every trial and restored on exit. See
reproduce/inputs/egress-inline-predictions.json for the registered outcomes.
"""
import argparse
import atexit
import json
import os
from pathlib import Path
import random
import re
import signal
import subprocess
import time

from interleaved import BoundedSeries, compact_search, confirm, ndr
from run_followup import VARIANT
from paths import hardware_lock

FLAG = 'xdp_tx_mpwqe'
SIZES = (64, 128, 192, 256, 257, 384)
BLOCKS = ('on', 'off', 'off', 'on', 'on', 'off')
REDIRECT = {'BENCH_XDP_PROG': 'xdp_redirect_prog', 'BENCH_DUT_DPDK_IRQ_CPU': '23', 'BENCH_DUT_AF_XDP_IRQ_CPU': '23'}


def read_flag(interface):
    text = subprocess.check_output(['ethtool', '--show-priv-flags', interface], text=True)
    return re.search(rf'^{FLAG}\s*:\s*(on|off)', text, re.M)[1]


def set_flag(interfaces, value):
    changed = [name for name in interfaces if read_flag(name) != value]
    for name in changed:
        subprocess.run(['ethtool', '--set-priv-flags', name, FLAG, value], check=True)
    if changed:
        deadline = time.monotonic() + 30
        while any(Path(f'/sys/class/net/{name}/operstate').read_text().strip() != 'up' for name in interfaces):
            if time.monotonic() > deadline:
                raise RuntimeError('Benchmark link did not return after the driver flag changed')
            time.sleep(.5)
        time.sleep(3)
    if any(read_flag(name) != value for name in interfaces):
        raise RuntimeError(f'{FLAG} readback differs from {value}')


def egress(path):
    """Driver transmit counters of the busier DUT port over the measured window."""
    def read(name):
        data = json.loads((Path(path) / 'raw' / name).read_text())['interfaces']
        return {(port, key): int(value['ethtool']['statistics'].get('tx_xsk_' + key, 0))
                for port, value in data.items() for key in ('xmit', 'inlnw', 'mpwqe', 'full')}
    before, after = read('paper-nic-measurement-before.json'), read('paper-nic-after.json')
    delta = {key: after[key] - before[key] for key in after}
    port = max({port for port, _ in delta}, key=lambda name: delta[name, 'xmit'])
    return {key: delta[port, key] for key in ('xmit', 'inlnw', 'mpwqe', 'full')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('output', 'inputs', 'profile', 'xdpsock', 'implementation', 'predictions'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--qualify-only', action='store_true')
    args = parser.parse_args()
    os.sched_setaffinity(0, {0})
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, ndr.stop)
    conditions = {
        'xpm-redirect': (VARIANT, REDIRECT | {'BENCH_IMPLEMENTATION_ROOT': str(args.implementation)}),
        'xdpsock': ('xdpsock_l2fwd', {'BENCH_XDPSOCK_BINARY': str(args.xdpsock), 'BENCH_DUT_IRQ_CPU': '23',
                                      'BENCH_REQUIRE_ZERO_COPY_AUDIT': '0'}),
    }
    rng = random.Random(20261226)
    with hardware_lock():
        run = BoundedSeries(args.output, args.inputs, args.profile, {
            'experiment': 'egress-inline-copy', 'flag': FLAG, 'sizes': SIZES, 'blocks': BLOCKS,
            'offered_pps': 3_000_000, 'seconds': 10, 'predictions_sha256': ndr.digest(args.predictions)})
        run.freeze(args.xdpsock, args.predictions, Path(__file__).resolve())
        ports = [run.config['DUT_AF_XDP'], run.config['DUT_DPDK']]
        original = {name: read_flag(name) for name in ports}
        ndr.save(args.output / 'original-flags.json', original)

        def restore():
            for name, value in original.items():
                set_flag([name], value)
        atexit.register(restore)
        rows = []

        def measure(name, flag, size, rate, seconds, phase, repeat):
            if any(read_flag(port) != flag for port in ports):
                raise RuntimeError('Driver flag changed outside this experiment')
            variant, environment = conditions[name]
            try:
                result = run.point(variant, size, rate, seconds, f'{name}-{flag}-{phase}', repeat, environment)
            except ndr.SourceCensored:
                return None
            rows.append({'system': name, 'flag': flag, 'frame_bytes': size, 'phase': phase, 'repeat': repeat,
                         'offered_mpps': result['offered_mpps'], 'rx_mpps': result['rx_mpps'],
                         'loss_pct': result['loss_pct'], **egress(run.rows[-1]['path'])})
            ndr.save(args.output / 'egress.json', rows)
            return result

        for flag in ('on', 'off'):
            set_flag(ports, flag)
            for name in conditions:
                result = measure(name, flag, 256, 100_000, 5, 'qualification', 1)
                if result is None or not ndr.loss_pass(result, 0):
                    raise RuntimeError(f'{name} failed zero-loss qualification with {FLAG} {flag}')
        if args.qualify_only:
            return
        for block, flag in enumerate(BLOCKS, 1):
            set_flag(ports, flag)
            trials = [(name, size) for name in conditions for size in SIZES]
            rng.shuffle(trials)
            for name, size in trials:
                measure(name, flag, size, 3_000_000, 10, 'fixed', block)
        # Capacity with and without the copy path, on the sizes it can reach.
        for size in (256, 192, 128):
            for flag in rng.sample(('on', 'off'), 2):
                set_flag(ports, flag)
                name = f'xpm-redirect-{flag}'
                confirm(run, size, {name: conditions['xpm-redirect']}, {name: 3_000_000}, rng, f'pdr-{flag}')


if __name__ == '__main__':
    main()
