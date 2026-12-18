#!/usr/bin/env python3
"""P4 diagnosis: profile the IRQ CPU (23) for XPM O2A and the adapter at one common load.

Runs one ordinary P4 point per selected system (same harness, placement and audits as
adapter_campaign.py) while `perf record` samples CPU 23, where both ports' queue IRQs
run. The question is why XPM's softirq cost per packet is higher than the adapter's.
Usage (root): adapter_profile.py <adapter_campaign args> --rate PPS [--size 64] [--duration 30]
"""
import fcntl
import os
from pathlib import Path
import signal
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adapter_campaign as ac  # noqa: E402
import ndrpdr as ndr  # noqa: E402

IRQ_CPU = '23'


class ProfileCampaign(ac.AdapterCampaign):
    def run(self):
        out = self.base / 'profiles'
        out.mkdir(exist_ok=True)
        for plan in self.manifest['protocol']['plans']:
            self.active_plan = plan
            data = out / f"{plan['kind']}-{self.args.size}-{self.args.rate}.perf.data"
            c2c = os.environ.get('PROFILE_MODE') == 'c2c'
            if c2c:
                data = data.with_name(data.name.replace('.perf.data', '.c2c.data'))
                cmd = ['perf', 'c2c', 'record', '-a', '-o', str(data), '--', 'sleep', str(self.args.duration + 40)]
            else:
                cmd = ['perf', 'record', '-q', '-C', IRQ_CPU, '-F', '2999', '-g', '-o', str(data)]
            perf = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                record = self.point(plan['variant'], self.args.size, self.args.rate,
                                    self.args.duration, 'profile', 1)
            finally:
                perf.send_signal(signal.SIGINT)
                perf.wait(timeout=120)
            if c2c:
                report = subprocess.run(['perf', 'c2c', 'report', '-i', str(data), '--stdio', '-c', 'tid,iaddr',
                                         '--full-symbols'], capture_output=True, text=True)
                name = f"{plan['kind']}-{self.args.size}-{self.args.rate}.c2c.txt"
            else:
                report = subprocess.run(['perf', 'report', '-i', str(data), '--stdio', '--no-children',
                                         '--sort', 'symbol', '-g', 'none', '--percent-limit', '0.3'],
                                        capture_output=True, text=True)
                name = f"{plan['kind']}-{self.args.size}-{self.args.rate}.report.txt"
            (out / name).write_text(report.stdout + report.stderr[-4000:])
            self.state.setdefault('profiles', {})[plan['kind']] = {
                'point': record['relative'], 'classification': record['classification'],
                'perf_data': str(data.relative_to(self.base))}
            self.flush()
        self.state.update(status='complete', current=None, completed_utc=ndr.now())
        self.flush()


def main():
    argv = sys.argv[1:]
    extra = {'--rate': None, '--size': '64', '--duration': '30'}
    rest = []
    i = 0
    while i < len(argv):
        if argv[i] in extra:
            extra[argv[i]] = argv[i + 1]
            i += 2
        else:
            rest.append(argv[i])
            i += 1
    if extra['--rate'] is None:
        sys.exit('--rate required')
    sys.argv = [sys.argv[0]] + rest
    parser_args = ac.argparse.ArgumentParser()
    for a in ('--output', '--generator', '--implementation-root', '--baseline', '--paired-env'):
        parser_args.add_argument(a, type=Path, required=a != '--paired-env')
    parser_args.add_argument('--pmd', default='fixed', choices=['fixed', 'fixed-txpath'])
    parser_args.add_argument('--systems', nargs='+', default=['xpm-o2a', 'adapter-dedicated'])
    args = parser_args.parse_args()
    args.qualify_only = False
    args.crossing_copy = False  # same defaults adapter_campaign.py leaves to ndrpdr
    args.rate, args.size, args.duration = int(extra['--rate']), int(extra['--size']), int(extra['--duration'])
    if os.geteuid() != 0:
        sys.exit('root required')
    os.sched_setaffinity(0, {0})
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, ndr.stop)
    campaign = None
    with (ac.ROOT / 'bench/results/.paper-hardware.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            campaign = ProfileCampaign(args)
            campaign.run()
        except Exception as exc:
            if campaign is not None:
                campaign.state.update(status='stopped', error=str(exc))
                campaign.flush()
            raise


if __name__ == '__main__':
    main()
