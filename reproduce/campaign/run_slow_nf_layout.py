#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Does transfer also stop in XPM's best core layout when a native NF is slow? Exploratory.

In that layout, overloaded copying nearly stops (run_copy_layout.py): the receive
pool runs empty and the export worker stalls. A slow native NF fills the same
crossing ring under transfer. This run overloads transfer at 1518 B with 400 and
800 ns of added work in the second native NF. Two 10 s trials each, random order.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import random
import signal

from interleaved import ndr
from paths import hardware_lock
from run_local_irq import build_record, conditions, interrupt_cpus
from run_same_program import Repeating
from run_xpm_layout import core_plan, layout

SIZE, WORK_NS, RATES = 1518, (400, 800), (4_300_000, 6_000_000)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ('output', 'inputs', 'profile', 'baseline', 'implementation', 'choice'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    os.sched_setaffinity(0, {0})
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, ndr.stop)
    build_record.verify(args.baseline)
    variant, environment = conditions(args.implementation, args.baseline)['xpm-remote']
    environment = environment | layout(json.loads(args.choice.read_text())['moved_worker']) | {'BENCH_CROSSING_COPY': '0', 'BENCH_NF_SPIN_INDEX': '1'}
    with hardware_lock():
        run = Repeating(args.output, args.inputs, args.profile, {
            'experiment': 'slow-nf-layout', 'kernel': platform.release(), 'one_queue': True, 'exploratory': True,
            'rates': RATES, 'added_ns': WORK_NS, 'environment': environment, 'variant': variant, 'choice_sha256': ndr.digest(args.choice)})
        run.freeze(Path(__file__).resolve())
        rng = random.Random('slow-nf-layout')
        for repeat in (1, 2):
            trials = [(work, rate) for work in WORK_NS for rate in RATES]
            rng.shuffle(trials)
            for work, rate in trials:
                try:
                    run.point(variant, SIZE, rate, 10, f'transfer-w{work}', repeat, environment | {'BENCH_NF_SPIN_NS': str(work)})
                except ndr.SourceCensored:
                    continue
                directory = Path(run.rows[-1]['path'])
                log = (directory / 'raw/manager.log').read_text(errors='replace')
                if (interrupt_cpus(directory) != {int(environment['BENCH_DUT_DPDK_IRQ_CPU'])} or f'"spin_ns":{work},"spin_index":1' not in log
                        or not all(line in log for line in core_plan(environment))):
                    raise RuntimeError('the trial left its layout or its added work')


if __name__ == '__main__':
    main()
