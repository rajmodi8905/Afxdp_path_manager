#!/usr/bin/env python3
"""Review experiment 2: qualified 1..4-NF chains, PDR and relative-load latency.

Run only after experiment 1 has stopped/completed and after rebuilding the
manager, nflib and NFs together. The expanded service-chain structure changes
the shared-memory ABI; old prebuilt secondary binaries cannot be reused.
"""

import argparse
import fcntl
import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys

from chain_plan import all_plans
import ndrpdr as ndr

ROOT = Path(__file__).resolve().parents[2]


def point_environment(plan, inputs, root):
    environment = {k: v for k, v in os.environ.items() if not k.startswith(('BENCH_', 'AFXDP_'))}
    environment.update({
        'BENCH_CAPACITY_MODE': '1', 'BENCH_REQUIRE_ZERO_COPY_AUDIT': '1',
        'BENCH_IMPLEMENTATION_ROOT': str(root),
        'BENCH_MANAGER_BINARY': str(inputs / 'onvm_mgr_combined'),
        'BENCH_BPF_OBJECT': str(inputs / 'af_xdp_kern.o'),
        'BENCH_CAPACITY_GENERATOR': str(inputs / 'bench_capacitygen'),
        'BENCH_CONFIG': str(inputs / 'chains.env'),
        # The unused domain has no workers; the historical harness still
        # validates both count variables, so use 1 for that inactive field.
        'BENCH_NATIVE_NFS': str(max(1, plan['native_nfs'])),
        'BENCH_ONVM_NFS': str(max(1, plan['onvm_nfs'])),
        'BENCH_DUT_LCORES': plan['dut_cpu_budget'],
        'BENCH_MANAGER_CORE': str(plan['manager_core']),
        'BENCH_EAL_MASTER_CORE': str(plan['eal_master_core']),
        'BENCH_DUT_IRQ_CPU': str(plan['irq_core']),
        'BENCH_NATIVE_NF_CORES': ','.join(map(str, plan['native_nf_cores'])),
        'BENCH_ONVM_NF_CORES': ','.join(map(str, plan['onvm_nf_cores'])),
    })
    return environment


class Chains(ndr.Campaign):
    def __init__(self, args):
        self.args = args
        self.root = ROOT
        self.base = args.output.resolve()
        if (ROOT / 'bench/results').resolve() not in self.base.parents:
            raise ValueError('output must be under the benchmark results root')
        self.base.mkdir(parents=True, exist_ok=True)
        self.inputs = self.base / 'inputs'
        self.inputs.mkdir(exist_ok=True)
        sys.path.insert(0, str(ROOT / 'bench/paper'))
        from run_point import verify_restoration
        self.restore_check = verify_restoration
        self.state_path = self.base / 'campaign-status.json'
        self.manifest_path = self.base / 'acquisition-manifest.json'
        self.state = json.loads(self.state_path.read_text()) if self.state_path.exists() else {
            'started_utc': ndr.now(), 'status': 'preparing', 'points': [],
            'cases': {}, 'current': None, 'error': None,
        }
        self.manifest = json.loads(self.manifest_path.read_text()) if self.manifest_path.exists() else self.prepare()
        self.verify()
        self.state.update(status='running', worker_pid=os.getpid(), error=None)
        self.flush()

    def prepare(self):
        artifacts = {
            'onvm_mgr_combined': ROOT / 'onvm/onvm_mgr/build/onvm_mgr_combined',
            'af_xdp_kern.o': ROOT / 'onvm/onvm_mgr/afxdp/af_xdp_kern.o',
            'bench_capacitygen': self.args.generator.resolve(),
        }
        for name, source in artifacts.items():
            shutil.copy2(source, self.inputs / name)
        config = (ROOT / 'bench/config/amma.env').read_text()
        overrides = {
            'DUT_BENCH_CPUS': '8-15,24-31', 'GEN_BENCH_CPUS': '1-7,16-23',
            'BENCH_QUEUE_COUNT': '1', 'BENCH_REPETITIONS': '5',
            'BENCH_FRAME_SIZES': '64,1024', 'BENCH_FIX_GOVERNOR': '1',
            'BENCH_GEN_QUEUES': '7', 'BENCH_GEN_FLOWS': '56',
            'BENCH_GEN_MASTER_CORE': '23',
        }
        lines = [line for line in config.splitlines() if line.split('=', 1)[0] not in overrides]
        config = '\n'.join(lines) + '\n' + ''.join(f'{k}={v}\n' for k, v in overrides.items())
        (self.inputs / 'chains.env').write_text(config)
        paths = {Path(__file__).resolve(), Path(ndr.__file__).resolve(),
                 Path(__file__).with_name('chain_plan.py').resolve(),
                 Path(__file__).with_name('runtime_cleanup.py').resolve()}
        for directory in ('bench/common', 'bench/paper', 'bench/capacity',
                          'bench/manager', 'bench/zerocopy', 'bench/generator/capacitygen',
                          'onvm/onvm_mgr/afxdp', 'onvm/onvm_nflib',
                          'examples/bridge', 'examples/simple_forward'):
            for path in (ROOT / directory).rglob('*'):
                if path.is_file() and '__pycache__' not in path.parts and (
                        path.suffix in ('.py', '.sh', '.c', '.h', '.o') or
                        path.name == 'Makefile' or os.access(path, os.X_OK)):
                    paths.add(path.resolve())
        paths.update(path.resolve() for path in self.inputs.iterdir() if path.is_file())
        protocol = {
            'experiment': 2, 'plans': all_plans(), 'frame_sizes_including_fcs': [64, 1024],
            'qualifications': '5s at 100kpps for shortest/longest chain of each kind and both sizes; require zero loss',
            'search': '5s passing/failing survey with 1% resolution, followed by independent five-run 30s PDR confirmations',
            'pdr_loss_pct': 0.1,
            'latency': 'Five fresh 30s runs at 50% of actual median confirmed PDR; delivered-packet latency with loss explicit. This is PDR-relative, not NDR-relative.',
            'controller_confirmation': 'Inherited tested confirmation backoff/refinement from ndrpdr.py',
            'claims': 'Finite-duration measured bounds; no RFC2544 certification. Only expanded-ABI rebuilt binaries used.',
            'placement': all_plans()[0]['placement_note'],
            'cpu_budget': '16 DUT CPUs and 15 generator CPUs; orchestration CPU0; fixed across all lengths',
            'source_queues': 7, 'dut_queues': 1, 'flow_count': 56,
            'baseline_comparability': 'Separate resource profile from experiment 1; do not compare the two campaigns as matched runs.',
            'git_sha': subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip(),
            'working_tree_patch': subprocess.check_output(['git', '-C', str(ROOT), 'diff', '--binary'], text=True),
        }
        manifest = {'created_utc': ndr.now(), 'protocol': protocol,
                    'sha256': {str(p): ndr.digest(p) for p in sorted(paths)}}
        ndr.save(self.manifest_path, manifest)
        return manifest

    def verify(self):
        revision = subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip()
        if revision != self.manifest['protocol']['git_sha']:
            raise RuntimeError('Chain implementation checkout changed during acquisition')
        for path, expected in self.manifest['sha256'].items():
            if ndr.digest(path) != expected:
                raise RuntimeError('Frozen chain acquisition input changed: ' + path)

    def flush(self):
        self.state['updated_utc'] = ndr.now()
        ndr.save(self.state_path, self.state)
        lines = ['# Review experiment 2: chain lengths', '',
                 f"Status: {self.state['status']}; completed cases {len(self.state['cases'])}/22.",
                 f"Current: {self.state['current']}", f"Error: {self.state['error']}", '',
                 'Mixed length 1 is inapplicable. A crossing needs two domains.', '',
                 '| Kind | Total NFs | Frame bytes | Confirmed PDR pps |',
                 '|---|---:|---:|---:|']
        for case in self.state['cases'].values():
            p = case['plan']
            lines.append(f"| {p['kind']} | {p['length']} | {case['frame_size']} | {case['pdr']['rate_pps']} |")
        (self.base / 'progress.md').write_text('\n'.join(lines) + '\n')

    def environment(self, plan):
        return point_environment(plan, self.inputs, ROOT)

    def validate_execution(self, output, plan):
        """Additional experiment-specific checks before recording a point."""
        return {}

    def validate_cached(self, record):
        """Additional experiment-specific checks before reusing a point."""

    def point(self, variant, size, rate, duration, phase, rep):
        if ndr.STOP:
            raise ndr.StopRequested('stop requested; last point cleanup completed')
        self.verify()
        plan = self.active_plan
        identity = [plan['kind'], plan['length'], variant, size, rate, duration, phase, rep]
        for record in self.state['points']:
            if record['identity'] == identity:
                if ndr.digest(self.base / record['relative'] / record['evidence_file']) != record['evidence_sha256']:
                    raise RuntimeError('Previously measured chain point changed')
                self.validate_cached(record)
                return record
        index = len(self.state['points']) + 1
        relative = f"points/{plan['kind']}/{plan['length']}/{size}/{index:05d}-{phase}-{rate}-r{rep}"
        output = self.base / relative
        output.parent.mkdir(parents=True, exist_ok=True)
        if output.exists():
            raise RuntimeError('Inspect unrecorded attempted chain point before resuming: ' + str(output))
        from runtime_cleanup import clean_point, ensure_capacity
        ensure_capacity()
        self.state['current'] = {'plan': plan, 'frame_size': size, 'rate_pps': rate,
                                 'duration': duration, 'phase': phase, 'repetition': rep,
                                 'directory': relative}
        self.flush()
        print(ndr.now(), 'START', relative, flush=True)
        with output.with_suffix('.log').open('w') as log:
            result = subprocess.run([
                sys.executable, str(ROOT / 'bench/paper/run_point.py'),
                '--variant', variant, '--frame-size', str(size), '--offered-pps', str(rate),
                '--duration', str(duration), '--repetition', str(rep), '--load-label', phase,
                '--output', str(output),
            ], env=self.environment(plan), stdout=log, stderr=subprocess.STDOUT)
        self.restore_check(output, variant)
        cleanup = clean_point(output, ROOT / 'bench/results')
        ndr.save(output / 'raw/runtime-cleanup.json', cleanup)
        if any(entry['status'] not in ('removed', 'absent') for entry in cleanup):
            raise RuntimeError('Runtime cleanup refused an active, locked or unsafe prefix')
        self.verify()
        path = output / ('point.json' if result.returncode == 0 else 'measurement-summary.json')
        if not path.exists():
            raise RuntimeError('Chain point failed before audited measurement: ' + relative)
        point = json.loads(path.read_text())
        related = self.validate_execution(output, plan)
        errors = set(point.get('errors', []))
        if errors and not errors <= ndr.SOURCE_ERRORS:
            raise RuntimeError(f'Chain integrity failed: {relative}: {sorted(errors)}')
        kind = 'source_censored' if errors or not point['generator_rate_pass'] else 'valid'
        if kind == 'valid' and (result.returncode or point.get('correctness_pass') is not True
                                or point.get('cleanup_verified') is not True
                                or point.get('nf_count') != plan['length']):
            raise RuntimeError('Unqualified chain point: ' + relative)
        record = {'identity': identity, 'relative': relative, 'classification': kind,
                  'evidence_file': path.name, 'evidence_sha256': ndr.digest(path),
                  'result': point, 'returncode': result.returncode,
                  'related_evidence_sha256': related}
        self.state['points'].append(record)
        self.flush()
        print(ndr.now(), 'DONE', relative, kind, 'loss_pct', point['loss_pct'], flush=True)
        return record

    def run(self):
        plans = self.manifest['protocol']['plans']
        for plan in plans:
            if plan['length'] not in ((2, 4) if plan['kind'] == 'mixed-o2a' else (1, 4)):
                continue
            self.active_plan = plan
            for size in (64, 1024):
                record = self.point(plan['variant'], size, 100000, 5, 'qualification', 1)
                if record['classification'] != 'valid' or not ndr.loss_pass(record['result'], 0):
                    raise RuntimeError('Chain endpoint low-load qualification failed: ' + record['relative'])
        if self.args.qualify_only:
            self.state.update(status='qualified', current=None)
            self.flush()
            return
        for plan in plans:
            self.active_plan = plan
            for size in (64, 1024):
                key = f"{plan['kind']}/{plan['length']}/{size}"
                if key in self.state['cases']:
                    continue
                maximum = math.floor(1e11 / ((size + 20) * 8))
                # A seed only selects the first offered rate; never evidence of capacity.
                survey = ndr.search(lambda rate: self.survey(plan['variant'], size, rate, .1),
                                    4000000, maximum, .1)
                pdr = self.confirm(plan['variant'], size, survey, .1, 'pdr')
                latency = []
                if pdr['rate_pps'] is not None:
                    rate = max(1, round(pdr['actual_offered_pps_median'] * .5))
                    latency = [self.point(plan['variant'], size, rate, 30, 'latency-0.5-pdr', rep)
                               for rep in range(1, 6)]
                    if any(r['classification'] != 'valid' for r in latency):
                        raise RuntimeError('Chain latency source censored; retain and inspect group')
                self.state['cases'][key] = {'plan': plan, 'frame_size': size, 'pdr': pdr,
                                           'latency_fraction_of_pdr': .5,
                                           'latency': [r['relative'] for r in latency]}
                self.flush()
        self.state.update(status='complete', current=None, completed_utc=ndr.now())
        self.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--generator', type=Path, required=True)
    parser.add_argument('--qualify-only', action='store_true')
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
            campaign = Chains(args)
            campaign.run()
        except Exception as exc:
            if campaign is not None:
                campaign.state.update(status='stopped', error=str(exc))
                campaign.flush()
            raise


if __name__ == '__main__':
    main()
