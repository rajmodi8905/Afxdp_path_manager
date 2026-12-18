#!/usr/bin/env python3
"""Experiment P4: XPM's O2A chain versus the simplest competing ONVM design.

Systems (same topology, generator, CPU budget, IRQ placement, frame sizes,
4 hops with the same path-accounting markers):
  xpm-o2a            XPM combined manager, 2 ONVM NFs -> crossing -> 2 native NFs
  adapter-dedicated  stock ONVM over the AF_XDP PMD; XPM's native function runs
                     in-process in two dedicated ONVM NF processes (one core each)
  adapter-fused      the two native functions fused into the second ONVM NF

For each size: PDR (<=0.1% loss) by the ndrpdr search and five-run 30 s
confirmations, then five 30 s latency runs at 10/50/90% of the confirmed
PDR's median actual offered rate. Sizes are interleaved across systems
(size outer, system inner) so session drift affects all three alike.
Qualification first: every system at 64 and 1518 B, 100 kpps, zero loss.
"""

import argparse
from collections import Counter
import fcntl
import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys

from chains import Chains
from adapter_plan import plan as adapter_plan, XPM_VARIANT, DUT_CPUS, GEN_CPUS
import ndrpdr as ndr

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'bench/baselines/onvm_af_xdp'))
import pmd_build
sys.path.insert(0, str(ROOT / 'bench/baselines/onvm_native_adapter'))
import build_record

SIZES = (64, 128, 1024, 1518)
FRACTIONS = (0.1, 0.5, 0.9)
CONFIG_OVERRIDES = {'DUT_BENCH_CPUS': DUT_CPUS, 'GEN_BENCH_CPUS': GEN_CPUS, 'BENCH_QUEUE_COUNT': '1',
                    'BENCH_REPETITIONS': '5', 'BENCH_FRAME_SIZES': ','.join(map(str, SIZES)),
                    'BENCH_FIX_GOVERNOR': '1', 'BENCH_GEN_QUEUES': '10', 'BENCH_GEN_FLOWS': '56',
                    'BENCH_GEN_MASTER_CORE': '22'}


def all_plans():
    plans = [{'kind': 'xpm-o2a', 'variant': XPM_VARIANT, 'length': 4}]
    for mode in ('dedicated', 'fused'):
        placement = adapter_plan(mode)
        plans.append({'kind': 'adapter-' + mode, 'variant': placement['variant'], 'length': 4,
                      'placement': placement})
    return plans


def point_environment(plan, inputs, xpm_root, baseline, pmd_variant):
    environment = {k: v for k, v in os.environ.items()
                   if not k.startswith(('BENCH_', 'AFXDP_', 'ONVM_AFXDP_'))}
    environment.update({
        'BENCH_CAPACITY_MODE': '1', 'BENCH_CONFIG': str(inputs / 'p4.env'),
        'BENCH_CAPACITY_GENERATOR': str(inputs / 'bench_capacitygen'),
        'BENCH_PAIRED_IRQ_CPU': '23', 'BENCH_NATIVE_NFS': '2', 'BENCH_ONVM_NFS': '2',
    })
    if plan['kind'] == 'xpm-o2a':
        environment.update({
            'BENCH_IMPLEMENTATION_ROOT': str(xpm_root),
            'BENCH_MANAGER_BINARY': str(inputs / 'onvm_mgr_combined'),
            'BENCH_BPF_OBJECT': str(inputs / 'af_xdp_kern.o'),
            'BENCH_REQUIRE_ZERO_COPY_AUDIT': '1',
        })
    else:
        environment.update({'BENCH_IMPLEMENTATION_ROOT': str(ROOT), 'ONVM_AFXDP_BUILD_ROOT': str(baseline),
                            pmd_build.ENV: pmd_variant})
    return environment


def expected_executables(plan, inputs, xpm_root, baseline, pmd_variant):
    if plan['kind'] == 'xpm-o2a':
        return Counter({str(inputs / 'onvm_mgr_combined'): 1,
                        str(xpm_root / 'examples/simple_forward/build/simple_forward'): 1,
                        str(xpm_root / 'examples/bridge/build/bridge'): 1})
    binaries = {'amma_onvm_l2fwd': str(ROOT / 'bench/baselines/open_netvm/build/amma_onvm_l2fwd'),
                'onvm_native_adapter_nf': str(build_record.NF)}
    result = Counter({str(pmd_build.manager(baseline, pmd_variant).resolve()): 1})
    for nf in plan['placement']['nfs']:
        result[binaries[nf['binary']]] += 1
    return result


def validate_point(output, plan, expected, hashes):
    metadata = json.loads((output / 'metadata.json').read_text())
    actual = metadata.get('running_dut_executables', [])
    if Counter(item['path'] for item in actual) != expected:
        raise RuntimeError('P4 point ran the wrong binaries or NF process count')
    if any(hashes.get(item['path']) != item['sha256'] for item in actual):
        raise RuntimeError('P4 running executable digest differs from the manifest')
    affinity = json.loads((output / 'raw/paper-thread-affinity.json').read_text())
    for role, budget in (('dut', set(range(23, 32))), ('generator', set(range(1, 23)))):
        threads = affinity.get(role, [])
        if not threads or any(not t['measured'] or not set(t['measured']) <= budget for t in threads):
            raise RuntimeError('P4 thread outside the fixed CPU budget: ' + role)
    if plan['kind'] != 'xpm-o2a':
        mains = {t['pid']: t['measured'] for t in affinity['dut'] if t['pid'] == t['tid']}
        cores = sorted(mains[item['pid']][0] for item in actual
                       if not item['path'].endswith('/onvm_mgr') and len(mains.get(item['pid'], [])) == 1)
        if cores != sorted(plan['placement']['nf_cores']):
            raise RuntimeError('P4 adapter NF main threads are not on their planned dedicated cores')
        audit = json.loads((output / 'raw/adapter-audit.json').read_text())
        if audit.get('passed') is not True:
            raise RuntimeError('P4 adapter audit failed: ' + ', '.join(audit.get('errors', [])))
    files = ['metadata.json', 'generator/result.json', 'raw/manager.log', 'raw/paper-thread-affinity.json',
             'raw/paper-efficiency.json', 'raw/state/capacity-steering.json']
    files += ['raw/zero-copy-audit.json'] if plan['kind'] == 'xpm-o2a' else \
        ['raw/adapter-audit.json', 'raw/adapter-build.json'] + \
        [f"raw/nf{nf['service']}.log" for nf in plan['placement']['nfs']]
    return {name: ndr.digest(output / name) for name in files}


class AdapterCampaign(Chains):
    def prepare(self):
        if subprocess.check_output(['git', '-C', str(ROOT), 'status', '--porcelain'], text=True).strip():
            raise RuntimeError('P4 harness checkout must be committed and clean')
        xpm = self.args.implementation_root.resolve()
        baseline = self.args.baseline.resolve()
        variant = self.args.pmd
        if variant == 'stock':
            raise RuntimeError('P4 uses the repaired PMD (fixed, or fixed-txpath for qualification)')
        pmd_evidence = pmd_build.verify(baseline, variant)
        adapter_evidence = build_record.verify(baseline)
        for name, source in {'onvm_mgr_combined': xpm / 'onvm/onvm_mgr/build/onvm_mgr_combined',
                             'af_xdp_kern.o': xpm / 'onvm/onvm_mgr/afxdp/af_xdp_kern.o',
                             'bench_capacitygen': self.args.generator.resolve()}.items():
            shutil.copy2(source, self.inputs / name)
        source_env = self.args.paired_env.resolve() if self.args.paired_env else ROOT / 'bench/config/amma.env'
        lines = [line for line in source_env.read_text().splitlines()
                 if line.split('=', 1)[0] not in CONFIG_OVERRIDES]
        (self.inputs / 'p4.env').write_text('\n'.join(lines) + '\n' +
                                            ''.join(f'{k}={v}\n' for k, v in CONFIG_OVERRIDES.items()))
        tracked = subprocess.check_output(['git', '-C', str(ROOT), 'ls-files', '-z']).decode().split('\0')
        paths = {ROOT / name for name in tracked if name and (ROOT / name).is_file() and
                 name.startswith(('bench/paper/', 'bench/common/', 'bench/capacity/', 'bench/review/',
                                  'bench/baselines/onvm_native_adapter/', 'bench/baselines/onvm_af_xdp/',
                                  'bench/baselines/open_netvm/', 'bench/generator/capacitygen/',
                                  'bench/manager/', 'bench/zerocopy/'))}
        paths.update({xpm / 'examples/simple_forward/build/simple_forward', xpm / 'examples/bridge/build/bridge',
                      ROOT / 'bench/baselines/open_netvm/build/amma_onvm_l2fwd', build_record.NF,
                      Path(adapter_evidence['record']), pmd_build.manager(baseline, variant),
                      pmd_build.root(baseline, variant) / 'build-manifest.json', baseline / 'build-manifest.json'})
        paths.update(p for p in self.inputs.iterdir() if p.is_file())
        protocol = {
            'experiment': 'P4-onvm-native-adapter', 'campaign_id': 'p4-adapter', 'plans': [p for p in all_plans() if p['kind'] in self.args.systems],
            'frame_sizes_including_fcs': list(SIZES), 'pdr_loss_pct': 0.1,
            'qualifications': 'every system at 64 and 1518 B, 100 kpps, 5 s, zero loss',
            'search': 'ndrpdr.search 5 s surveys to 1% resolution; five fresh 30 s confirmations (ndrpdr confirm)',
            'latency': 'five fresh 30 s runs at 10/50/90% of the median actual offered confirmed PDR',
            'order': 'size outer, system inner', 'cpu_budget': 'DUT 23-31 (NUMA3), generator 1-22, controller 0',
            'irq': 'both DUT ports queue IRQ on CPU23 (BENCH_PAIRED_IRQ_CPU=23)',
            'pmd_variant': variant, 'pmd_build': pmd_evidence, 'adapter_build': adapter_evidence,
            'paired_env_source': str(source_env),
            'implementation_root': str(xpm), 'baseline_root': str(baseline),
            'xpm_implementation_git_sha': subprocess.check_output(['git', '-C', str(xpm), 'rev-parse', 'HEAD'],
                                                                  text=True).strip(),
            'git_sha': subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip(),
            'claims': 'Finite-duration measured bounds; no RFC2544 certification.',
        }
        manifest = {'created_utc': ndr.now(), 'protocol': protocol,
                    'sha256': {str(p.resolve()): ndr.digest(p) for p in sorted(paths)}}
        ndr.save(self.manifest_path, manifest)
        return manifest

    def verify(self):
        super().verify()
        protocol = self.manifest['protocol']
        if (str(self.args.baseline.resolve()) != protocol['baseline_root']
                or str(self.args.implementation_root.resolve()) != protocol['implementation_root']
                or self.args.pmd != protocol['pmd_variant']):
            raise RuntimeError('P4 campaign inputs changed (baseline, implementation or PMD variant)')

    def environment(self, plan):
        protocol = self.manifest['protocol']
        return point_environment(plan, self.inputs, Path(protocol['implementation_root']),
                                 Path(protocol['baseline_root']), protocol['pmd_variant'])

    def validate_execution(self, output, plan):
        protocol = self.manifest['protocol']
        expected = expected_executables(plan, self.inputs, Path(protocol['implementation_root']),
                                        Path(protocol['baseline_root']), protocol['pmd_variant'])
        return validate_point(output, plan, expected, self.manifest['sha256'])

    def validate_cached(self, record):
        output = self.base / record['relative']
        for name, digest in record.get('related_evidence_sha256', {}).items():
            if ndr.digest(output / name) != digest:
                raise RuntimeError('P4 raw evidence changed: ' + name)

    def flush(self):
        self.state['updated_utc'] = ndr.now()
        ndr.save(self.state_path, self.state)
        lines = ['# P4: XPM O2A versus stock ONVM with an in-process native-function adapter', '',
                 f"Status: {self.state['status']}; completed cases {len(self.state['cases'])}/{len(self.manifest['protocol']['plans']) * len(SIZES)}.",
                 f"Current: {self.state['current']}", f"Error: {self.state['error']}", '',
                 '| System | Frame bytes | Confirmed PDR pps |', '|---|---:|---:|']
        for case in self.state['cases'].values():
            lines.append(f"| {case['plan']['kind']} | {case['frame_size']} | {case['pdr']['rate_pps']} |")
        (self.base / 'progress.md').write_text('\n'.join(lines) + '\n')

    def run(self):
        plans = self.manifest['protocol']['plans']
        for plan in plans:
            self.active_plan = plan
            for size in (64, 1518):
                record = self.point(plan['variant'], size, 100000, 5, 'qualification', 1)
                if record['classification'] != 'valid' or not ndr.loss_pass(record['result'], 0):
                    raise RuntimeError('P4 low-load qualification failed: ' + record['relative'])
        if self.args.qualify_only:
            self.state.update(status='qualified', current=None)
            self.flush()
            return
        for size in SIZES:
            for plan in plans:
                self.active_plan = plan
                key = f"{plan['kind']}/{size}"
                if key in self.state['cases']:
                    continue
                maximum = math.floor(1e11 / ((size + 20) * 8))
                survey = ndr.search(lambda rate: self.survey(plan['variant'], size, rate, .1),
                                    2000000, maximum, .1)
                pdr = self.confirm(plan['variant'], size, survey, .1, 'pdr')
                latency = {}
                if pdr['rate_pps'] is not None:
                    for fraction in FRACTIONS:
                        rate = max(1, round(pdr['actual_offered_pps_median'] * fraction))
                        group = [self.point(plan['variant'], size, rate, 30, f'latency-{fraction}', rep)
                                 for rep in range(1, 6)]
                        if any(r['classification'] != 'valid' for r in group):
                            raise RuntimeError('P4 latency group source censored; inspect it')
                        latency[str(fraction)] = [r['relative'] for r in group]
                self.state['cases'][key] = {'plan': plan, 'frame_size': size, 'pdr': pdr, 'latency': latency}
                self.flush()
        self.state.update(status='complete', current=None, completed_utc=ndr.now())
        self.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--generator', type=Path, required=True, help='bench_capacitygen binary')
    parser.add_argument('--implementation-root', type=Path, required=True, help='XPM build under test')
    parser.add_argument('--baseline', type=Path, required=True, help='ONVM_AFXDP_BUILD_ROOT with adapter build')
    parser.add_argument('--pmd', default='fixed', choices=['fixed', 'fixed-txpath'])
    parser.add_argument('--paired-env', type=Path, help='crossing-profile env of the loss/load campaign')
    parser.add_argument('--qualify-only', action='store_true')
    parser.add_argument('--systems', nargs='+', default=['xpm-o2a', 'adapter-dedicated', 'adapter-fused'],
                        choices=['xpm-o2a', 'adapter-dedicated', 'adapter-fused'],
                        help='subset of systems (recorded in the protocol); default all three')
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('root required')
    os.sched_setaffinity(0, {0})
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, ndr.stop)
    campaign = None
    with (ROOT / 'bench/results/.paper-hardware.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            campaign = AdapterCampaign(args)
            campaign.run()
        except Exception as exc:
            if campaign is not None:
                campaign.state.update(status='stopped', error=str(exc))
                campaign.flush()
            raise


if __name__ == '__main__':
    main()
