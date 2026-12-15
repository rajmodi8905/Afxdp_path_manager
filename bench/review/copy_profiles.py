#!/usr/bin/env python3
"""Review experiment 3: interleaved copy A/B and separately sampled functions.

Two genuine secondary NFs, one queue, a fixed eight-CPU DUT budget. Baseline
and release managers retain their own compatible secondary binaries. Sampling
runs are never selected as uninstrumented throughput measurements.
"""

import argparse
import fcntl
import json
import re
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys

import ndrpdr as ndr

ROOT = Path(__file__).resolve().parents[2]
VARIANT = 'combined_manager_onvm_only'
SIZES = (64, 128, 512, 1024)
RATES = (1000000, 8000000)
REVISIONS = {'copy': 'cc8b53a42e5f5bb550fe3cca6cc2344d11f440dc',
             'zero': '341ee4b84299f28326a2d8f772533af4bd23ec53'}


def ordered_builds(repetition):
    return ('copy', 'zero') if repetition % 2 else ('zero', 'copy')


class Campaign:
    def __init__(self, args):
        self.args = args
        self.base = args.output.resolve()
        if (ROOT / 'bench/results').resolve() not in self.base.parents:
            raise ValueError('output must be under the benchmark results root')
        self.base.mkdir(parents=True, exist_ok=True)
        self.inputs = self.base / 'inputs'
        self.inputs.mkdir(exist_ok=True)
        self.roots = {'copy': args.copy_root.resolve(), 'zero': args.zero_root.resolve()}
        self.state_path = self.base / 'campaign-status.json'
        self.manifest_path = self.base / 'acquisition-manifest.json'
        self.state = json.loads(self.state_path.read_text()) if self.state_path.exists() else {
            'status': 'preparing', 'started_utc': ndr.now(), 'points': [], 'cases': {},
            'current': None, 'error': None,
        }
        self.manifest = json.loads(self.manifest_path.read_text()) if self.manifest_path.exists() else self.prepare()
        sys.path.insert(0, str(ROOT / 'bench/paper'))
        from run_point import verify_restoration
        self.restore_check = verify_restoration
        self.verify()
        self.state.update(status='running', worker_pid=os.getpid(), error=None)
        self.flush()

    def prepare(self):
        sys.path.insert(0, str(ROOT / 'bench/common'))
        from metadata import parse_env
        config = parse_env(self.args.config)
        expected = {'DUT_BENCH_CPUS': '24-31', 'GEN_BENCH_CPUS': '1-23',
                    'BENCH_QUEUE_COUNT': '1', 'BENCH_GEN_QUEUES': '11',
                    'BENCH_GEN_FLOWS': '56', 'BENCH_GEN_MASTER_CORE': '23'}
        if any(config.get(key) != value for key, value in expected.items()):
            raise ValueError('Use the declared fixed-budget standalone A/B configuration')
        for kind, root in self.roots.items():
            revision = subprocess.check_output(['git', '-C', str(root), 'rev-parse', 'HEAD'], text=True).strip()
            if revision != REVISIONS[kind]:
                raise ValueError(f'Wrong {kind} implementation revision: {revision}')
            directory = self.inputs / kind
            directory.mkdir(exist_ok=True)
            for name, source in {
                'onvm_mgr_combined': root / 'onvm/onvm_mgr/build/onvm_mgr_combined',
                'af_xdp_kern.o': root / 'onvm/onvm_mgr/afxdp/af_xdp_kern.o',
            }.items():
                shutil.copy2(source, directory / name)
        shutil.copy2(self.args.generator, self.inputs / 'bench_capacitygen')
        shutil.copy2(self.args.config, self.inputs / 'standalone.env')
        paths = {Path(__file__).with_name('runtime_cleanup.py').resolve()}
        for directory in ('bench/common', 'bench/paper', 'bench/capacity', 'bench/efficiency',
                          'bench/manager/onvm_only', 'bench/zerocopy', 'bench/review',
                          'bench/generator/capacitygen'):
            for path in (ROOT / directory).rglob('*'):
                if path.is_file() and '__pycache__' not in path.parts and (
                        path.suffix in ('.py', '.sh', '.c', '.h', '.json') or path.name == 'Makefile'):
                    paths.add(path.resolve())
        for root in self.roots.values():
            for directory in ('onvm/onvm_mgr', 'onvm/onvm_nflib', 'onvm/lib', 'include',
                              'bench/common', 'examples/simple_forward', 'examples/bridge'):
                for path in (root / directory).rglob('*'):
                    if path.is_file() and path.suffix in ('.c', '.h'):
                        paths.add(path.resolve())
            for nf in ('simple_forward', 'bridge'):
                paths.add((root / f'examples/{nf}/build/{nf}').resolve())
        paths.update(p.resolve() for p in self.inputs.rglob('*') if p.is_file())
        protocol = {
            'experiment': 3, 'sizes_including_fcs': list(SIZES), 'offered_pps': list(RATES),
            'repetitions': 5, 'measurement_seconds': 30, 'warmup_seconds': 5,
            'qualification': 'Both builds at 100kpps and both endpoint sizes; uninstrumented plus each sampling event, five seconds, zero loss required.',
            'workload': 'Two standard secondary NFs; one queue; DUT24-31, IRQ26; source1-23 with11 queues and56 flows.',
            'ordering': 'Within each rate/size/repetition pair, copy-first for odd repetitions and zero-first for even repetitions.',
            'uninstrumented_cases': 8, 'sampling_events': ['cycles', 'cache-misses'],
            'profile_scope': 'Fresh separate instrumented runs at the same rates; flat instruction-pointer event samples, not exact per-call cost. Keep unresolved/kernel samples and PMU skid caveat. Reject lost/throttled sample streams.',
            'throughput_scope': 'Offered-load stress comparison, not NDR; DUT loss retained, source errors censor and stop for inspection. Profiled runs excluded from uninstrumented throughput summaries.',
            'copy_contract': 'Positive packet/byte copy coverage plus real NF-stage and socket ownership evidence. NIC-to-XSK zero-copy remains enabled in both builds.',
            'implementation_roots': {k: str(v) for k, v in self.roots.items()},
            'implementation_revisions': REVISIONS,
            'harness_git_sha': subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip(),
        }
        manifest = {'created_utc': ndr.now(), 'protocol': protocol,
                    'sha256': {str(p): ndr.digest(p) for p in sorted(paths)}}
        ndr.save(self.manifest_path, manifest)
        return manifest

    def verify(self):
        if self.manifest['protocol'].get('implementation_revisions', REVISIONS) != REVISIONS:
            raise RuntimeError('Implementation revisions differ from the campaign manifest')
        revision = subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip()
        if revision != self.manifest['protocol']['harness_git_sha']:
            raise RuntimeError('Copy profiling harness checkout changed')
        for kind, root in self.roots.items():
            if str(root) != self.manifest['protocol']['implementation_roots'][kind]:
                raise RuntimeError('Implementation path changed')
            revision = subprocess.check_output(['git', '-C', str(root), 'rev-parse', 'HEAD'], text=True).strip()
            if revision != REVISIONS[kind]:
                raise RuntimeError('Implementation revision changed')
        for path, expected in self.manifest['sha256'].items():
            if ndr.digest(path) != expected:
                raise RuntimeError('Frozen A/B profiling input changed: ' + path)

    def flush(self):
        self.state['updated_utc'] = ndr.now()
        ndr.save(self.state_path, self.state)

    def point(self, kind, size, rate, phase, repetition, event=None):
        if ndr.STOP:
            raise ndr.StopRequested('stop requested; last point cleanup completed')
        self.verify()
        identity = [kind, size, rate, phase, repetition, event]
        for record in self.state['points']:
            if record['identity'] == identity:
                if ndr.digest(self.base / record['relative'] / record['evidence_file']) != record['evidence_sha256']:
                    raise RuntimeError('Previously acquired A/B evidence changed')
                if record['classification'] != 'valid':
                    raise RuntimeError('Previously source-censored A/B point still requires inspection')
                return record
        duration = 5 if phase == 'qualification' else 30
        index = len(self.state['points']) + 1
        relative = f"points/{kind}/{size}/{index:05d}-{phase}-{event or 'none'}-{rate}-r{repetition}"
        output = self.base / relative
        if output.exists():
            raise RuntimeError('Inspect unrecorded A/B attempt before retry: ' + relative)
        from runtime_cleanup import clean_point, ensure_capacity
        ensure_capacity()
        output.parent.mkdir(parents=True, exist_ok=True)
        environment = {k: v for k, v in os.environ.items() if not k.startswith(('BENCH_', 'AFXDP_'))}
        environment.update({
            'BENCH_CAPACITY_MODE': '1', 'BENCH_NATIVE_NFS': '2', 'BENCH_ONVM_NFS': '2',
            'BENCH_IMPLEMENTATION_ROOT': str(self.roots[kind]),
            'BENCH_MANAGER_BINARY': str(self.inputs / kind / 'onvm_mgr_combined'),
            'BENCH_BPF_OBJECT': str(self.inputs / kind / 'af_xdp_kern.o'),
            'BENCH_CAPACITY_GENERATOR': str(self.inputs / 'bench_capacitygen'),
            'BENCH_CONFIG': str(self.inputs / 'standalone.env'), 'BENCH_DUT_IRQ_CPU': '26',
            'BENCH_REQUIRE_ZERO_COPY_AUDIT': '1' if kind == 'zero' else '0',
            'BENCH_REQUIRE_COPY_AUDIT': '1' if kind == 'copy' else '0',
        })
        if event:
            environment['BENCH_PROFILE_EVENT'] = event
        self.state['current'] = {'identity': identity, 'directory': relative}
        self.flush()
        print(ndr.now(), 'START', relative, flush=True)
        with output.with_suffix('.log').open('w') as log:
            result = subprocess.run([
                sys.executable, str(ROOT / 'bench/paper/run_point.py'), '--variant', VARIANT,
                '--frame-size', str(size), '--offered-pps', str(rate), '--duration', str(duration),
                '--repetition', str(repetition), '--load-label', phase, '--output', str(output),
            ], env=environment, stdout=log, stderr=subprocess.STDOUT)
        self.restore_check(output, VARIANT)
        cleanup = clean_point(output, ROOT / 'bench/results')
        ndr.save(output / 'raw/runtime-cleanup.json', cleanup)
        if any(entry['status'] not in ('removed', 'absent') for entry in cleanup):
            raise RuntimeError('Runtime cleanup refused an active, locked or unsafe prefix')
        self.verify()
        path = output / ('point.json' if result.returncode == 0 else 'measurement-summary.json')
        if not path.exists():
            raise RuntimeError('A/B attempt failed before audited measurement: ' + relative)
        point = json.loads(path.read_text())
        metadata = json.loads((output / 'metadata.json').read_text())
        expected_executables = {str(self.inputs / kind / 'onvm_mgr_combined')}
        expected_executables.update(str(self.roots[kind] / f'examples/{nf}/build/{nf}')
                                    for nf in ('simple_forward', 'bridge'))
        actual = metadata.get('running_dut_executables', [])
        if len(actual) != 3 or {item['path'] for item in actual} != expected_executables:
            raise RuntimeError('A/B did not run the selected manager and its two compatible secondary binaries')
        if any(item['sha256'] != self.manifest['sha256'][item['path']] for item in actual):
            raise RuntimeError('Running A/B executable digest differs')
        if metadata.get('implementation_git_sha') != REVISIONS[kind]:
            raise RuntimeError('Running A/B implementation revision differs')
        errors = set(point.get('errors', []))
        if errors and not errors <= ndr.SOURCE_ERRORS:
            raise RuntimeError('A/B packet/ownership integrity failed: ' + relative + ': ' + str(sorted(errors)))
        classification = 'source_censored' if errors or not point['generator_rate_pass'] else 'valid'
        if classification == 'valid' and (result.returncode or point.get('correctness_pass') is not True
                                         or point.get('cleanup_verified') is not True
                                         or point.get('nf_count') != 2
                                         or point.get('instrumented_profile_run') != bool(event)):
            raise RuntimeError('A/B measurement unqualified: ' + relative)
        record = {'identity': identity, 'relative': relative, 'classification': classification,
                  'evidence_file': path.name, 'evidence_sha256': ndr.digest(path),
                  'returncode': result.returncode, 'result': point}
        self.state['points'].append(record)
        self.flush()
        print(ndr.now(), 'DONE', relative, classification, 'loss_pct', point['loss_pct'], flush=True)
        if classification != 'valid':
            raise RuntimeError('A/B source censored; preserve both sides and inspect common offered rate: ' + relative)
        return record

    def run(self):
        for kind in ('copy', 'zero'):
            for size in (64, 1024):
                for event in (None, 'cycles', 'cache-misses'):
                    point = self.point(kind, size, 100000, 'qualification', 1, event)
                    if not ndr.loss_pass(point['result'], 0):
                        raise RuntimeError('A/B endpoint low-load qualification lost packets')
        if self.args.qualify_only:
            self.state.update(status='qualified', current=None)
            self.flush()
            return
        for size in SIZES:
            for rate in RATES:
                for event in (None, 'cycles', 'cache-misses'):
                    key = f"{size}/{rate}/{event or 'uninstrumented'}"
                    if key in self.state['cases']:
                        continue
                    groups = {'copy': [], 'zero': []}
                    for repetition in range(1, 6):
                        for kind in ordered_builds(repetition):
                            record = self.point(kind, size, rate, 'profile' if event else 'final', repetition, event)
                            groups[kind].append(record['relative'])
                    self.state['cases'][key] = {'frame_size': size, 'offered_pps': rate,
                                               'event': event, 'groups': groups}
                    self.flush()
        self.state.update(status='complete', current=None, completed_utc=ndr.now())
        self.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--copy-root', type=Path, required=True)
    parser.add_argument('--zero-root', type=Path, required=True)
    parser.add_argument('--generator', type=Path, required=True)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--qualify-only', action='store_true')
    parser.add_argument('--zero-revision', default=REVISIONS['zero'],
                        help='full commit of the zero-copy implementation root (default: the review build); '
                             'recorded in the manifest and checked on resume')
    args = parser.parse_args()
    if not re.fullmatch(r'[0-9a-f]{40}', args.zero_revision):
        parser.error('--zero-revision must be a full 40-hex commit id')
    REVISIONS['zero'] = args.zero_revision
    if os.geteuid() != 0:
        parser.error('root required for hardware measurements')
    os.sched_setaffinity(0, {0})
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, ndr.stop)
    worker = None
    with (ROOT / 'bench/results/.paper-hardware.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            worker = Campaign(args)
            worker.run()
        except BaseException as exc:
            if worker is not None:
                worker.state.update(status='stopped', error=str(exc))
                worker.flush()
            raise


if __name__ == '__main__':
    main()
