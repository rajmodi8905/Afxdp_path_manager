#!/usr/bin/env python3
"""Resumable, loss-threshold throughput and load-relative latency acquisition."""

import argparse
import csv
from datetime import datetime, timezone
import fcntl
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import signal
import statistics
import subprocess
import sys

VARIANTS = (
    'combined_manager_native_only', 'combined_manager_onvm_only', 'zero_copy_ipc_o2a',
    'xdp_tx', 'dpdk_l2fwd', 'flash_vanilla', 'upstream_open_netvm',
    'kni_physical_recirculation',
    # Mixed-chain and deployment workloads.
    'zero_copy_ipc_a2o', 'e5_throughput_o2a',
)
# P5: 1518 B = standard Ethernet MTU (1514 B frame data + FCS).
SIZES = (64, 128, 512, 1024, 1518)
DEFAULT_VARIANTS = VARIANTS[:8]
DEFAULT_SIZES = (64, 128, 512, 1024)
CROSSING_VARIANTS = ('zero_copy_ipc_o2a', 'zero_copy_ipc_a2o', 'e5_throughput_o2a')
STOP = False
SOURCE_ERRORS = {
    'generator_rx_missed', 'generator_rx_nombuf', 'generator_rx_errors',
    'generator_tx_errors', 'tx_allocation_failures', 'recirculation_tx_drops',
    'generator_physical_tx_shortfall',
    'physical generator TX does not cover measured controlled packets',
    # Collector interval failures reject the trial and permit a bounded retry.
    'collector window differs from generator interval by more than 1%',
}


# Bottleneck-model tests (paper Sec. 4), opt-in: CLI option -> launcher variable.
MODEL_OPTIONS = {
    'nf_spin_ns': 'BENCH_NF_SPIN_NS',                  # T1: W ns per packet ...
    'nf_spin_index': 'BENCH_NF_SPIN_INDEX',            # ... in this native NF
    'dut_af_xdp_irq_cpu': 'BENCH_DUT_AF_XDP_IRQ_CPU',  # T2: Port 0 queue IRQ
    'dut_dpdk_irq_cpu': 'BENCH_DUT_DPDK_IRQ_CPU',      # T2: Port 1 queue IRQ
}
SPIN_VARIANTS = ('combined_manager_native_only', 'zero_copy_ipc_o2a')
IRQ_ROLES = {'dut_af_xdp_irq_cpu': 'DUT_AF_XDP', 'dut_dpdk_irq_cpu': 'DUT_DPDK'}


def model_perturbation(args, steered_roles):
    """Validated model-test options as launcher variables; {} when none is set.

    steered_roles(variant) lists the DUT roles whose queue IRQ capacity mode
    places for that variant (bench/capacity/capacity_support.py).
    """
    values = {name: getattr(args, name, None) for name in MODEL_OPTIONS}
    if values['nf_spin_ns'] is None:
        if values['nf_spin_index'] is not None:
            raise ValueError('--nf-spin-index needs --nf-spin-ns')
    else:
        if not 0 <= values['nf_spin_ns'] <= 1000000:
            raise ValueError('--nf-spin-ns must be within 0..1000000')
        if values['nf_spin_index'] is None:
            values['nf_spin_index'] = 1  # T1: the second NF of the two-NF chain
        if not 0 <= values['nf_spin_index'] < 2:
            raise ValueError('--nf-spin-index must name one of the two native NFs (0 or 1)')
        if any(v not in SPIN_VARIANTS for v in args.variants):
            raise ValueError('--nf-spin-ns needs native NFs; select only ' + ', '.join(SPIN_VARIANTS))
    for name, role in IRQ_ROLES.items():
        if values[name] is None:
            continue
        if values[name] < 0:
            raise ValueError(f'--{name.replace("_", "-")} must be a CPU number')
        if any(role not in steered_roles(v) for v in args.variants):
            raise ValueError(f'--{name.replace("_", "-")}: a selected variant steers no {role} IRQ')
    return {MODEL_OPTIONS[name]: str(value) for name, value in values.items() if value is not None}


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(path):
    result = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def save(path, value):
    pending = path.with_suffix(path.suffix + '.pending')
    pending.write_text(json.dumps(value, indent=2, sort_keys=True) + '\n')
    pending.replace(path)


def effective_hashes(initial, controller, amendments):
    """Allow only explicit, hash-chained controller amendments; runtime stays frozen."""
    hashes = dict(initial)
    for amendment in amendments:
        name = amendment['target']
        if name != str(controller) or hashes.get(name) != amendment['old_sha256']:
            raise ValueError('Invalid controller amendment target or predecessor')
        for side in ('old', 'new'):
            if digest(amendment[side + '_source']) != amendment[side + '_sha256']:
                raise ValueError('Controller amendment source digest differs')
        hashes[name] = amendment['new_sha256']
    return hashes


def teardown_hashes(initial, harness, amendments):
    """Permit only the explicitly retained two-site process-disappearance fix."""
    hashes = dict(initial)
    for amendment in amendments:
        name = amendment['target']
        if name != str(harness) or hashes.get(name) != amendment['old_sha256']:
            raise ValueError('Invalid teardown amendment target or predecessor')
        for side in ('old', 'new'):
            if digest(amendment[side + '_source']) != amendment[side + '_sha256']:
                raise ValueError('Teardown amendment source digest differs')
        old = Path(amendment['old_source']).read_text()
        expected = old.replace('    except FileNotFoundError:\n        return None\n',
                               '    except (FileNotFoundError, ProcessLookupError):\n        return None\n', 1)
        expected = expected.replace('        os.kill(pid, signal.SIGINT)\n',
                                    '        try:\n            os.kill(pid, signal.SIGINT)\n'
                                    '        except ProcessLookupError:\n            return\n', 1)
        if expected == old or Path(amendment['new_source']).read_text() != expected:
            raise ValueError('Teardown amendment changes more than the declared disappearance fix')
        hashes[name] = amendment['new_sha256']
    return hashes


def loss_pass(point, threshold):
    # E5 points filter by policy: loss is unintended loss over the expected
    # deliveries (bench/p5/accounting.py); every other point expects all.
    expected = point.get('expected_packets', point['offered_packets'])
    return (point.get('correctness_pass') is True
            and point.get('generator_rate_pass') is True
            and point.get('cleanup_verified') is True
            and expected > 0
            and 0 <= point['received_packets'] <= expected <= point['offered_packets']
            and (expected - point['received_packets'])
            / expected * 100 <= threshold)


class SourceCensored(RuntimeError):
    pass


class StopRequested(RuntimeError):
    pass


def stop(signum, frame):
    global STOP
    STOP = True


def survey_majority(measure, threshold, attempts=5):
    """Return the verdict that first reaches two valid short trials.

    This is the majority of three valid trials: it stops once two agree and
    takes a third only on disagreement. A censored trial is re-measured, up to
    `attempts` trials in all, so one source error cannot cap the search.
    """
    results = {True: [], False: []}
    for rep in range(1, attempts + 1):
        try:
            point = measure(rep)
        except SourceCensored:
            continue
        verdict = loss_pass(point, threshold)
        results[verdict].append(point)
        if len(results[verdict]) >= 2:
            return results[verdict][0]
    raise SourceCensored('No two valid short trials agree')


def confirmation_trial(measure, retries=2):
    """Retry a source-censored observation at its original rate and repeat."""
    observed = []
    for retry in range(retries + 1):
        record = measure(retry)
        observed.append(record)
        if record['classification'] == 'valid':
            return record, observed
    return None, observed


def marginal_confirmation(group, threshold):
    """One fresh group at a rate with mixed but predominantly passing trials."""
    return len(group) == 5 and 3 <= sum(loss_pass(x['result'], threshold) for x in group) < 5


def search(measure, seed, maximum, threshold):
    """Measured passing lower bound and failing/censored upper; never assume pass."""
    rate = min(maximum, max(1000, round(seed * 0.5)))
    low = None
    high = None
    source_limited = False
    upper_censored = False
    while low is None:
        try:
            point = measure(rate)
        except SourceCensored:
            source_limited = True
            point = None
        if point is not None and loss_pass(point, threshold):
            low = rate
            break
        high = rate
        upper_censored = point is None
        if rate <= 1000:
            return {'passing_pps': None, 'upper_pps': high,
                    'source_limited': source_limited, 'reason': 'no passing survey down to 1000 pps'}
        rate = max(1000, rate // 2)
    if low == maximum:
        return {'passing_pps': low, 'upper_pps': None, 'source_limited': False, 'wire_rate_reached': True}
    if high is None:
        rate = min(maximum, max(low + 1000, round(seed * 1.25)))
        while rate > low:
            try:
                point = measure(rate)
            except SourceCensored:
                source_limited = True
                high = rate
                upper_censored = True
                break
            if not loss_pass(point, threshold):
                high = rate
                upper_censored = False
                break
            low = rate
            if low == maximum:
                return {'passing_pps': low, 'upper_pps': None,
                        'source_limited': False, 'wire_rate_reached': True}
            rate = min(maximum, rate * 2)
    while high - low > max(1000, math.ceil(low * 0.01)):
        rate = (low + high) // 2
        try:
            point = measure(rate)
        except SourceCensored:
            high = rate
            source_limited = True
            upper_censored = True
            continue
        if loss_pass(point, threshold):
            low = rate
        else:
            high = rate
            upper_censored = False
    return {'passing_pps': low, 'upper_pps': high,
            'source_limited': upper_censored, 'source_censoring_observed': source_limited,
            'relative_resolution': 0.01}


class Campaign:
    def __init__(self, args):
        self.args = args
        self.root = args.harness_root.resolve()
        self.base = args.output.resolve()
        if (self.root / 'bench/results').resolve() not in self.base.parents:
            raise ValueError('output must be under harness bench/results')
        self.base.mkdir(parents=True, exist_ok=True)
        self.inputs = self.base / 'inputs'
        self.inputs.mkdir(exist_ok=True)
        sys.path.insert(0, str(self.root / 'bench/paper'))
        from run_point import verify_restoration
        self.restore_check = verify_restoration
        self.state_path = self.base / 'campaign-status.json'
        if self.state_path.exists():
            self.state = json.loads(self.state_path.read_text())
        else:
            self.state = {'started_utc': now(), 'status': 'preparing', 'current': None,
                          'points': [], 'cases': {}, 'error': None}
        self.manifest_path = self.base / 'acquisition-manifest.json'
        # Opt-in model-test options; not part of a point's identity, so a
        # campaign keeps the set it was prepared with.
        self.perturbation = getattr(args, 'model_perturbation', None) or {}
        if self.manifest_path.exists():
            self.manifest = json.loads(self.manifest_path.read_text())
        else:
            self.prepare()
        if self.manifest['protocol'].get('model_perturbation', {}) != self.perturbation:
            raise RuntimeError('Campaign was prepared with different model-test options: '
                               + json.dumps(self.manifest['protocol'].get('model_perturbation', {})))
        self.verify()
        recorded = self.manifest['protocol'].get('crossing_handoff', 'zero-copy')
        if recorded != ('copy' if args.crossing_copy else 'zero-copy'):
            raise RuntimeError(f'campaign was created with crossing_handoff={recorded}; '
                               'resume it with the same --crossing-copy setting')
        self.state.update(status='running', worker_pid=os.getpid(), error=None)
        self.flush()

    def prepare(self):
        import shutil
        implementation = self.args.implementation_root.resolve()
        previous = self.root / 'bench/results/zero-copy-manager-20261202/inputs'
        artifacts = {
            'onvm_mgr_combined': implementation / 'onvm/onvm_mgr/build/onvm_mgr_combined',
            'af_xdp_kern.o': implementation / 'onvm/onvm_mgr/afxdp/af_xdp_kern.o',
            # P5 variants need the generator built from this tree (IPv4/UDP
            # mode, --promiscuous); --generator-binary selects it.
            'bench_capacitygen': (self.args.generator_binary.resolve()
                                  if getattr(self.args, 'generator_binary', None)
                                  else previous / 'bench_capacitygen'),
            'standalone.env': previous / 'standalone.env',
            'paired.env': previous / 'paired.env',
        }
        for name, source in artifacts.items():
            shutil.copy2(source, self.inputs / name)
        text = (self.inputs / 'standalone.env').read_text()
        queues = getattr(self.args, 'xdp_tx_queues', 8)
        (self.inputs / 'xdp.env').write_text(text.replace('BENCH_QUEUE_COUNT=1', f'BENCH_QUEUE_COUNT={queues}'))
        for name in ('standalone.env', 'paired.env', 'xdp.env'):
            path = self.inputs / name
            path.write_text(path.read_text().replace('BENCH_REPETITIONS=3', 'BENCH_REPETITIONS=5'))
        from campaign import freeze_files
        hashes = freeze_files(self.inputs / 'standalone.env')
        for directory in ('bench/capacity', 'bench/generator/capacitygen', 'bench/zerocopy'):
            for path in (self.root / directory).rglob('*'):
                if path.is_file() and ('__pycache__' not in path.parts) and (
                        path.suffix in ('.py', '.c', '.h', '.sh') or path.name == 'Makefile'):
                    hashes[str(path.resolve())] = digest(path)
        for path in self.inputs.iterdir():
            if path.is_file():
                hashes[str(path)] = digest(path)
        for name in ('simple_forward', 'bridge'):
            path = implementation / f'examples/{name}/build/{name}'
            hashes[str(path)] = digest(path)
        hashes[str(Path(__file__).resolve())] = digest(Path(__file__))
        protocol = {
            'variants': list(VARIANTS), 'sizes_including_fcs': list(SIZES),
            # Control experiment E1: the O2A crossing copies into a fresh
            # destination-slice frame instead of transferring ownership.
            'crossing_handoff': 'copy' if self.args.crossing_copy else 'zero-copy',
            'xdp_tx_queues': getattr(self.args, 'xdp_tx_queues', 8),
            'qualification_rate_pps': self.args.qualification_rate,
            'survey_seconds': 5, 'survey_repetitions': 3, 'survey_max_attempts': 5,
            'measurement_seconds': 30, 'warmup_seconds': 5,
            'repetitions': 5, 'ndr_loss_pct': 0, 'pdr_loss_pct': 0.1,
            'search': 'Seed from historical stress throughput only as a starting guess. '
                      'Use a majority of three short trials at each rate. Expand to wire limit, bisect to 1% '
                      'of passing pps (minimum 1000pps resolution). Source errors censor, never pass.',
            'confirmation': 'Five valid 30 s trials per candidate at 98% of passing survey pps. '
                            'Replace censored trials at the same rate up to twice. Repeat one marginal '
                            'group (three or four passes) at the same rate before backoff or refinement. '
                            'Retain every trial and pass fraction; only five passing trials confirm.',
            'latency': 'Fresh five-run groups at 10/50/90% of median actual offered confirmed PDR pps; '
                       'per-run CDF/samples and p50/p95/p99/p99.9 retained. Delivered packets only; '
                       'loss/reordering explicit. Undefined if PDR not demonstrated.',
            'confidence_intervals': 'Approximate 95% percentile bootstrap CI of run-level medians, '
                                    '10000 resamples, fixed seed; five independent runs. '
                                    'Run-level percentile medians are not pooled percentiles.',
            'claims': 'Finite-duration observed NDR/PDR bounds, not full RFC2544 certification.',
            'ordering': 'Reordering reported independently; identity/duplicate/path/ownership errors stop.',
            'cpu_budgets': {'standalone_dut': '24-31', 'standalone_source': '1-23',
                            'crossing_dut': '23-31', 'crossing_source': '1-22', 'controller': '0'},
            'measurement_isolation': 'No background compilation/packaging; serial hardware lock across stage. '
                                     'Campaign host isolation (bench/common/host_isolation.py): boost off, '
                                     'performance governor and C1 maximum on CPUs 1-31, system/user slices '
                                     'and init.scope confined to CPU 0; per point all movable IRQs other than '
                                     'the DUT NIC queues moved off the DUT and generator CPUs.',
            'implementation_git_sha': subprocess.check_output(
                ['git', '-C', str(implementation), 'rev-parse', 'HEAD'], text=True).strip(),
            'harness_git_sha': subprocess.check_output(
                ['git', '-C', str(self.root), 'rev-parse', 'HEAD'], text=True).strip(),
        }
        if self.perturbation:
            protocol['model_perturbation'] = dict(self.perturbation)
        save(self.inputs / 'protocol.json', protocol)
        self.manifest = {'created_utc': now(), 'protocol': protocol,
                         'implementation_root': str(implementation), 'sha256': hashes}
        save(self.manifest_path, self.manifest)

    def verify(self):
        # Housekeeping implementation is part of the controller amendment,
        # without changing the frozen packet-processing harness or binaries.
        helper = Path(__file__).with_name('runtime_cleanup.py')
        if digest(helper) != 'edd8fd30d15b377e2ec93758611f983228e73ce980f5cf1864eb3713f7f0a0fe':
            raise RuntimeError('Frozen runtime cleanup helper changed')
        path = self.base / 'controller-amendments.json'
        amendments = json.loads(path.read_text()) if path.exists() else []
        hashes = effective_hashes(self.manifest['sha256'], Path(__file__).resolve(), amendments)
        path = self.base / 'teardown-amendments.json'
        amendments = json.loads(path.read_text()) if path.exists() else []
        hashes = teardown_hashes(hashes, self.root / 'bench/paper/measure_point.py', amendments)
        for name, expected in hashes.items():
            if digest(name) != expected:
                raise RuntimeError('Frozen acquisition input changed: ' + name)

    def flush(self):
        self.state['updated_utc'] = now()
        save(self.state_path, self.state)
        cases = self.state['cases']
        lines = ['# PR review experiment 1: NDR/PDR and latency vs load', '',
                 f"Status: {self.state['status']}. Completed full-matrix cases: {len(cases)}/32.",
                 f"Current selection: {list(self.args.variants)} / sizes {list(self.args.sizes)}.",
                 f"Current: {self.state['current']}", f"Error: {self.state['error']}", '',
                 '| Variant | Bytes | Confirmed NDR pps | Confirmed PDR pps |',
                 '|---|---:|---:|---:|']
        for key, case in cases.items():
            lines.append(f"| {case['variant']} | {case['frame_size']} | "
                         f"{case['ndr'].get('rate_pps')} | {case['pdr'].get('rate_pps')} |")
        (self.base / 'progress.md').write_text('\n'.join(lines) + '\n')

    def point(self, variant, size, rate, duration, phase, rep):
        if STOP:
            raise StopRequested('stop requested; last point cleanup completed')
        self.verify()
        identity = (variant, size, rate, duration, phase, rep)
        for old in self.state['points']:
            if tuple(old['identity']) == identity:
                if digest(self.base / old['relative'] / old['evidence_file']) != old['evidence_sha256']:
                    raise RuntimeError('Previously measured point changed')
                if old['classification'] == 'acquisition_failed':
                    # Only explicitly inspected/recorded failed attempts get
                    # a fresh directory. They never become measurement data.
                    continue
                return old
        index = len(self.state['points']) + 1
        relative = f'points/{variant}/{size}/{index:05d}-{phase}-{rate}-r{rep}'
        output = self.base / relative
        output.parent.mkdir(parents=True, exist_ok=True)
        if output.exists():
            raise RuntimeError('Unrecorded attempted point exists; inspect it before resuming: ' + str(output))
        from runtime_cleanup import ensure_capacity
        ensure_capacity()
        paired = variant in CROSSING_VARIANTS + ('kni_physical_recirculation',)
        profile = 'paired.env' if paired else ('xdp.env' if variant == 'xdp_tx' else 'standalone.env')
        environment = {k: v for k, v in os.environ.items() if not k.startswith('BENCH_')}
        environment.update({
            'BENCH_CAPACITY_MODE': '1', 'BENCH_NATIVE_NFS': '2',
            'BENCH_IMPLEMENTATION_ROOT': self.manifest['implementation_root'],
            'BENCH_MANAGER_BINARY': str(self.inputs / 'onvm_mgr_combined'),
            'BENCH_BPF_OBJECT': str(self.inputs / 'af_xdp_kern.o'),
            'BENCH_CAPACITY_GENERATOR': str(self.inputs / 'bench_capacitygen'),
            'BENCH_CONFIG': str(self.inputs / profile),
            'BENCH_FLASH_SINGLE_QUEUE_IRQ_CPU': '31',
        })
        if paired:
            environment['BENCH_PAIRED_IRQ_CPU'] = '23'
        if variant in ('combined_manager_native_only', 'combined_manager_onvm_only') + CROSSING_VARIANTS:
            environment['BENCH_REQUIRE_ZERO_COPY_AUDIT'] = '1'
        if variant in CROSSING_VARIANTS and self.args.crossing_copy:
            environment['BENCH_CROSSING_COPY'] = '1'
        environment.update(self.perturbation)
        self.state['current'] = dict(variant=variant, frame_size=size, requested_pps=rate,
                                     duration=duration, phase=phase, repetition=rep, directory=relative)
        self.flush()
        print(now(), 'START', relative, flush=True)
        with output.with_suffix('.log').open('w') as stream:
            completed = subprocess.run([
                sys.executable, str(self.root / 'bench/paper/run_point.py'),
                '--variant', variant, '--frame-size', str(size), '--offered-pps', str(rate),
                '--duration', str(duration), '--repetition', str(rep), '--load-label', phase,
                '--output', str(output),
            ], env=environment, stdout=stream, stderr=subprocess.STDOUT)
        self.restore_check(output, variant)
        from runtime_cleanup import clean_point
        cleanup = clean_point(output, self.root / 'bench/results')
        save(output / 'raw/runtime-cleanup.json', cleanup)
        if any(entry['status'] not in ('removed', 'absent') for entry in cleanup):
            raise RuntimeError('Runtime state is still active, locked or unsafe; inspect cleanup evidence')
        self.verify()
        path = output / ('point.json' if completed.returncode == 0 else 'measurement-summary.json')
        if not path.exists():
            self.state['error'] = 'Point failed before producing audited measurements: ' + relative
            self.flush()
            raise RuntimeError(self.state['error'])
        point = json.loads(path.read_text())
        errors = set(point.get('errors', []))
        if errors and not errors <= SOURCE_ERRORS:
            raise RuntimeError(f'Packet/ownership/measurement integrity failed: {relative}: {sorted(errors)}')
        kind = 'source_censored' if errors or not point['generator_rate_pass'] else 'valid'
        if kind == 'valid' and (completed.returncode or point.get('correctness_pass') is not True
                                or point.get('cleanup_verified') is not True):
            raise RuntimeError('Unqualified point: ' + relative)
        record = dict(identity=list(identity), relative=relative, classification=kind,
                      evidence_file=path.name, evidence_sha256=digest(path),
                      result=point, returncode=completed.returncode)
        self.state['points'].append(record)
        self.flush()
        print(now(), 'DONE', relative, kind, 'loss_pct', point['loss_pct'], flush=True)
        return record

    def survey(self, variant, size, rate, threshold):
        def measure(rep):
            record = self.point(variant, size, rate, 5, 'survey', rep)
            if record['classification'] == 'source_censored':
                raise SourceCensored(record['relative'])
            return record['result']

        return survey_majority(measure, threshold)

    def confirm(self, variant, size, result, threshold, name):
        rate = result['passing_pps']
        if rate is None:
            return {'rate_pps': None, 'reason': result['reason'], 'survey': result}
        rate = max(1000, int(rate * 0.98))
        attempts = []
        failed_rates = []

        def group_at(candidate, phase):
            group = []
            observed = []
            for rep in range(1, 6):
                def measure(retry):
                    label = phase if retry == 0 else f'{phase}-source-retry{retry}'
                    return self.point(variant, size, candidate, 30, label, rep)
                record, trials = confirmation_trial(measure)
                observed.extend(trials)
                if record is not None:
                    group.append(record)
            source_error = len(group) < 5
            passing = sum(loss_pass(r['result'], threshold) for r in group)
            passed = passing == 5
            attempts.append({'rate_pps': candidate, 'phase': phase,
                             'classification': 'pass' if passed else ('source_censored' if source_error else 'loss'),
                             'valid_trials': len(group), 'passing_trials': passing,
                             'records': [r['relative'] for r in observed]})
            return group, passed, source_error

        def confirm_candidate(candidate, phase):
            group, passed, source_error = group_at(candidate, phase)
            if not passed and marginal_confirmation(group, threshold):
                return group_at(candidate, phase + '-repeat-group')
            return group, passed, source_error

        selected = None
        for candidate in range(64):
            group, passed, source_error = confirm_candidate(rate, name)
            if passed:
                selected = group
                break
            if not source_error:
                failed_rates.append(rate)
            if rate == 1000:
                break
            # Small backoff near the survey estimate, then reach genuinely low
            # rates if sporadic long-run loss invalidates the short survey.
            factor = 0.8 if source_error else (0.95 if candidate < 11 else 0.75)
            rate = max(1000, int(rate * factor))
        if selected is None:
            return {'rate_pps': None, 'reason': 'No complete five-run group down to the 1000pps floor',
                    'survey': result, 'attempts': attempts}
        higher_failed = [r for r in failed_rates if r > rate]
        upper = min(higher_failed) if higher_failed else None
        upper_kind = 'loss' if upper is not None else None
        while upper is not None and upper - rate > max(1000, math.ceil(rate * 0.01)):
            candidate = (rate + upper) // 2
            group, passed, source_error = confirm_candidate(candidate, name + '-refine')
            if passed:
                rate, selected = candidate, group
            else:
                upper = candidate
                upper_kind = 'source_censored' if source_error else 'loss'
        return {'rate_pps': rate, 'actual_offered_pps_median': statistics.median(
                    r['result']['offered_mpps'] * 1e6 for r in selected),
                'records': [r['relative'] for r in selected], 'survey': result,
                'attempts': attempts, 'confirmation_upper_pps': upper,
                'confirmation_upper_kind': upper_kind,
                'confirmation_relative_resolution': 0.01 if upper is not None else None}

    def run(self):
        # Qualify both size endpoints for every architecture before any search.
        for variant in self.args.variants:
            for size in sorted({64, 1024} | ({1518} if 1518 in self.args.sizes else set())):
                record = self.point(variant, size, self.args.qualification_rate, 5, 'qualification', 1)
                if record['classification'] != 'valid':
                    raise RuntimeError('Endpoint qualification failed: ' + record['relative'])
        seeds = {}
        for root in (self.root, self.args.implementation_root):
            for name, metric in (('paper/generated/loss_load_pdr.csv', 'rx_mpps'),
                                 ('results/final_results.csv', 'rx_mpps_median')):
                path = root / name
                if not path.is_file():
                    continue
                with path.open() as stream:
                    for row in csv.DictReader(stream):
                        if row.get(metric):
                            key = row['variant'], int(row['frame_size'])
                            seeds.setdefault(key, float(row[metric]) * 1e6)
        for variant in self.args.variants:
            for size in self.args.sizes:
                key = f'{variant}/{size}'
                if key in self.state['cases']:
                    continue
                maximum = math.floor(1e11 / ((size + 20) * 8))
                surveys = {}
                confirmations = {}
                for name, threshold in (('ndr', 0.0), ('pdr', 0.1)):
                    surveys[name] = search(lambda rate: self.survey(variant, size, rate, threshold),
                                           seeds.get((variant, size), 1_000_000), maximum, threshold)
                    confirmations[name] = self.confirm(variant, size, surveys[name], threshold, name)
                latency = {}
                # Latency is anchored to the confirmed PDR (review F3): the
                # zero-loss NDR is unstable and would compare systems at
                # different real loads.
                anchor = confirmations['pdr']
                if anchor['rate_pps'] is not None:
                    for fraction in (0.1, 0.5, 0.9):
                        rate = max(1, round(anchor['actual_offered_pps_median'] * fraction))
                        group = [self.point(variant, size, rate, 30, f'latency-{fraction}', rep)
                                 for rep in range(1, 6)]
                        if any(r['classification'] != 'valid' for r in group):
                            raise RuntimeError('Latency source rate/collector failed; review preserved group')
                        latency[str(fraction)] = [r['relative'] for r in group]
                self.state['cases'][key] = dict(variant=variant, frame_size=size,
                                               **confirmations, latency=latency,
                                               latency_basis='fraction of confirmed PDR')
                self.flush()
        self.state.update(status='complete', current=None, completed_utc=now())
        self.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--harness-root', type=Path, required=True)
    parser.add_argument('--implementation-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--variants', nargs='+', choices=VARIANTS, default=list(DEFAULT_VARIANTS))
    parser.add_argument('--sizes', nargs='+', type=int, choices=SIZES, default=list(DEFAULT_SIZES))
    parser.add_argument('--qualification-rate', type=int, default=56000,
                        help='Endpoint qualification rate in pps (default 56000). E5 at 1024/1518 B needs a '
                             'rate below the stock ONVM aes_encrypt NF\'s own compute ceiling (~15-22 kpps).')
    parser.add_argument('--generator-binary', type=Path,
                        help='capacitygen built from this tree (required by e5_throughput_o2a)')
    parser.add_argument('--xdp-tx-queues', type=int, default=8, choices=range(1, 9), metavar='1..8',
                        help='receive queues for the xdp_tx ceiling (default 8; 1 gives the single-queue ceiling)')
    parser.add_argument('--crossing-copy', action='store_true',
                        help='control experiment: the O2A crossing copies each packet into a fresh '
                             'destination-slice frame (recorded in the protocol; zero_copy_ipc_o2a only)')
    model = parser.add_argument_group('bottleneck-model tests (opt-in; recorded in the protocol)')
    model.add_argument('--nf-spin-ns', type=int, help='T1: busy-wait W ns per packet in one native NF')
    model.add_argument('--nf-spin-index', type=int,
                       help='T1: 0-based native chain position of that NF (default 1, the second)')
    model.add_argument('--dut-af-xdp-irq-cpu', type=int, help='T2: CPU for the DUT_AF_XDP (Port 0) queue IRQ')
    model.add_argument('--dut-dpdk-irq-cpu', type=int, help='T2: CPU for the DUT_DPDK (Port 1) queue IRQ')
    args = parser.parse_args()
    if args.crossing_copy and (len(args.variants) != 1 or args.variants[0] not in
                               ('zero_copy_ipc_o2a', 'zero_copy_ipc_a2o')):
        parser.error('--crossing-copy applies only to one crossing variant (o2a or a2o)')
    if 'e5_throughput_o2a' in args.variants and not args.generator_binary:
        parser.error('e5_throughput_o2a needs --generator-binary (capacitygen IPv4/UDP mode from this tree)')
    sys.path.insert(0, str(args.harness_root.resolve() / 'bench/capacity'))
    from capacity_support import steered_roles
    try:
        args.model_perturbation = model_perturbation(args, steered_roles)
    except ValueError as error:
        parser.error(str(error))
    if os.geteuid() != 0:
        parser.error('root required for hardware acquisition')
    os.sched_setaffinity(0, {0})
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, stop)
    campaign = None
    with (args.harness_root / 'bench/results/.paper-hardware.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            campaign = Campaign(args)
            campaign.run()
        except Exception as exc:
            if campaign is not None:
                campaign.state.update(status='stopped', error=str(exc))
                campaign.flush()
            raise


if __name__ == '__main__':
    main()
