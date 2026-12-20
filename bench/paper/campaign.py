#!/usr/bin/env python3
"""Serial, resumable acquisition for the seven authorized non-IPC variants.

Survey points locate a rate; only independent 30 s, five-repetition groups
enter the final tables. A generator ceiling is never a DUT saturation claim.
"""
import argparse
import difflib
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tarfile

from run_point import ROOT, RUNNERS, verify_restoration
from contract import onvm_frame_limit_evidence

SIZES = (64, 128, 256, 512, 1024, 1518)
LATENCY_VARIANTS = tuple(v for v in RUNNERS if v not in ('xdp_tx', 'dpdk_l2fwd'))
GENERATOR_FAILURES = {
    'generator_rx_missed', 'generator_rx_nombuf', 'generator_rx_errors',
    'generator_tx_errors', 'tx_allocation_failures', 'recirculation_tx_drops',
    'generator_physical_tx_shortfall',
    'physical generator TX does not cover measured controlled packets',
}


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1048576), b''):
            h.update(block)
    return h.hexdigest()


def save(path, value):
    temporary = path.with_name(path.name + '.pending')
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + '\n')
    temporary.replace(path)


def supported(variant, size):
    return not (variant == 'combined_manager_onvm_only' and size == 1518)


def classify(point):
    errors = set(point.get('errors', []))
    if errors:
        return 'generator_censored' if errors <= GENERATOR_FAILURES else 'invalid'
    if point.get('correctness_pass') is not True:
        return 'invalid'
    if point.get('generator_rate_pass') is not True:
        return 'generator_censored'
    return 'sustainable' if point.get('sustainable') is True else 'dut_loss'


def valid_group(group):
    return len(group)==5 and all(kind in ('sustainable','dut_loss') for point,kind in group)


def freeze_files(config):
    paths = {Path(config).resolve(), Path(__file__).resolve()}
    source_suffixes = {'.py', '.sh', '.c', '.h', '.mk', '.patch', '.json', '.ko', '.o'}
    for relative in ('bench/common', 'bench/baselines', 'bench/manager',
                     'bench/generator/pointgen', 'onvm/onvm_mgr/afxdp'):
        for path in (ROOT / relative).rglob('*'):
            if not path.is_file() or '__pycache__' in path.parts:
                continue
            if path.suffix in source_suffixes or path.name == 'Makefile' or os.access(path, os.X_OK):
                paths.add(path.resolve())
    for relative in ('bench/paper/measure_point.py', 'bench/paper/run_point.py',
                     'bench/paper/contract.py', 'onvm/onvm_mgr/build/onvm_mgr_combined',
                     'bench/.build/kni_bridge/source/kernel/linux/kni/rte_kni.ko',
                     'onvm/onvm_mgr/afxdp/af_xdp_kern.o'):
        paths.add((ROOT / relative).resolve())
    for path in (ROOT / 'bench/.build').glob('*/build-manifest.json'):
        paths.add(path.resolve())
    # Include the upstream binaries actually invoked by their launch scripts.
    flash = json.loads((ROOT / 'bench/.build/flash_vanilla/build-manifest.json').read_text())
    for path in Path(flash['build_directory']).rglob('*'):
        if path.is_file() and os.access(path, os.X_OK):
            paths.add(path.resolve())
    upstream = ROOT / 'bench/.build/open_netvm/upstream/onvm/onvm_mgr/build/onvm_mgr'
    if not upstream.is_file():
        # Resolve the local checkout from the existing launcher, never download.
        candidates = list((ROOT / 'bench/.build/open_netvm').rglob('onvm_mgr'))
        candidates = [p for p in candidates if p.is_file() and os.access(p, os.X_OK)]
        if len(candidates) != 1:
            raise RuntimeError('cannot identify pristine OpenNetVM manager binary')
        upstream = candidates[0]
    paths.add(upstream.resolve())
    return {str(path): digest(path) for path in sorted(paths)}


class Campaign:
    def __init__(self, output, config, continue_on_loss=False):
        self.output, self.config = output, config
        self.state_path = output / 'campaign-status.json'
        self.manifest_path = output / 'acquisition-manifest.json'
        if self.state_path.exists():
            self.state = json.loads(self.state_path.read_text())
            if self.state['config'] != str(config):
                raise RuntimeError('resume config mismatch')
        else:
            self.state = dict(schema_version=1, started_utc=now(), config=str(config),
                              status='preparing', points=[], cases={}, completed_variants=[],
                              final_points=0, current=None, unsupported=[])
        self.manifest = json.loads(self.manifest_path.read_text()) if self.manifest_path.exists() else None
        self.continue_on_loss = continue_on_loss
        self.amendment_path = output / 'protocol-amendment-loss-observations.json'
        self.amendment = None

    def verify(self):
        for path, expected in self.manifest['sha256'].items():
            if path == str(Path(__file__).resolve()) and self.amendment:
                expected = self.amendment['campaign_sha256']
            if not Path(path).is_file() or digest(path) != expected:
                raise RuntimeError(f'frozen acquisition input changed: {path}')

    def amend_loss_policy(self):
        if not self.continue_on_loss:
            if self.amendment_path.exists():
                raise RuntimeError('resume this amended campaign with --continue-on-loss')
            return
        if self.amendment_path.exists():
            self.amendment = json.loads(self.amendment_path.read_text())
            if self.amendment['original_manifest_sha256'] != digest(self.manifest_path):
                raise RuntimeError('original acquisition manifest changed after amendment')
            return
        source = Path(__file__).resolve()
        with tarfile.open(self.output / 'acquisition-inputs.tar.gz', 'r:gz') as archive:
            original = archive.extractfile(str(source.relative_to(ROOT))).read()
        if hashlib.sha256(original).hexdigest() != self.manifest['sha256'][str(source)]:
            raise RuntimeError('original archived campaign source differs from original manifest')
        amendment = dict(schema_version=1, created_utc=now(),
            authorization='User: Even if there is some loss, continue and get final results.',
            original_manifest_sha256=digest(self.manifest_path),
            original_campaign_sha256=self.manifest['sha256'][str(source)],
            campaign_sha256=digest(source),
            report_sha256=digest(ROOT/'bench/paper/report.py'),
            measurement_inputs_changed=False,
            policy='Retain valid packet-loss observations and continue; never relax the 0.01% sustainable threshold or call a lossy result zero-loss.',
            latency_policy='Report delivered-packet quantiles with explicit loss; zero received packets means unavailable latency.',
            scheduling='First confirm 64-byte B1 XDP_TX/DPDK capacities, then complete five repetitions per low-load configuration using the original first-repetition seed, followed by the remaining capacity/load matrix.',
            zero_loss_max_candidates=3,
            unavailable_rates='Record not demonstrated when bounded search cannot confirm sustainable or zero-loss rate; continue other cases.')
        self.amendment = amendment
        self.verify()  # All DUT/generator/collector inputs must still match.
        save(self.amendment_path, amendment)
        (self.output / 'campaign-loss-observations.py').write_bytes(source.read_bytes())
        (self.output / 'report-loss-observations.py').write_bytes((ROOT/'bench/paper/report.py').read_bytes())
        (self.output / 'campaign-policy-change.patch').write_text(''.join(difflib.unified_diff(
            original.decode().splitlines(True), source.read_text().splitlines(True),
            fromfile='original/campaign.py', tofile='loss-observations/campaign.py')))

    def prepare(self):
        if self.manifest is None:
            files = freeze_files(self.config)
            self.manifest = dict(schema_version=1, created_utc=now(), sha256=files,
                                 command=sys.argv, seed=20261201,
                                 measured_seconds=30, repetitions=5, warmup_seconds=5,
                                 low_load_pps=1000, coarse_load_percent=[10,25,50,75,90,100],
                                 survey_seconds=5, survey_relative_resolution=.01,
                                 confirmation_guard_fraction=.02, confirmation_backoff=.05,
                                 confirmation_max_attempts=10,
                                 latency_fractions=[.5,.9,.99],
                                 excluded_variant='direct_internal_handoff',
                                 latency_loss_policy='report loss and raw delivered-packet tails; never call a lossy distribution uncensored')
            save(self.manifest_path, self.manifest)
            with tarfile.open(self.output / 'acquisition-inputs.tar.gz', 'w:gz') as archive:
                for path in files:
                    archive.add(path, arcname=str(Path(path).relative_to(ROOT)), recursive=False)
            with (self.output / 'workspace-changes.patch').open('w') as stream:
                subprocess.run(['git','diff','--binary'], cwd=ROOT, stdout=stream, check=True)
        self.amend_loss_policy()
        self.verify()
        evidence = onvm_frame_limit_evidence(
            self.output.parent / 'integrated-qualification/combined_manager_onvm_only/frame-1518')
        if not evidence:
            raise RuntimeError('missing independent evidence for ONVM compatibility 1518-byte exception')
        self.state['unsupported'] = [evidence]
        if self.amendment:
            self.state['protocol_amendment'] = str(self.amendment_path)
            self.state['loss_policy'] = self.amendment['policy']
        self.state.update(status='running', worker_pid=os.getpid(), last_error=None)
        self.update()

    def update(self):
        complete = []
        for variant in RUNNERS:
            if all(self.state['cases'].get(f'{variant}/{size}',{}).get('complete',False)
                   and (variant not in LATENCY_VARIANTS or
                        {p['repetition'] for p in self.state['points']
                         if p['variant']==variant and p['frame_size']==size and
                         p['phase']=='low-load' and p['final']}=={1,2,3,4,5})
                   for size in SIZES if supported(variant,size)):
                complete.append(variant)
        self.state['completed_variants'] = complete
        self.state['updated_utc'] = now()
        save(self.state_path, self.state)
        rows = []
        for variant in RUNNERS:
            low = sum(p['variant']==variant and p['phase']=='low-load' and p['final']
                      for p in self.state['points'])
            cases = sum(self.state['cases'].get(f'{variant}/{size}',{}).get('complete',False)
                        for size in SIZES if supported(variant,size))
            total = sum(supported(variant,size) for size in SIZES)
            rows.append(f'| {variant} | {cases}/{total} | {low} |')
        text = ('# Final paper benchmark progress\n\n'
                f"Updated (UTC): {self.state['updated_utc']}. Campaign: **{self.state['status']}**.\n\n"
                f"- Final benchmark variants completed: **{len(self.state['completed_variants'])}/7**.\n"
                f"- Audited final 30-second measurement points: **{self.state['final_points']}**.\n"
                '- Low-load final phase planned: **145 points** (29 supported cases × 5 repetitions).\n'
                '- Scope includes KNI; direct cross-runtime IPC is excluded.\n'
                '- ONVM compatibility 1518 bytes: measured unsupported (1024-byte copy bound).\n'
                '- Calibration/survey points and failed attempts never count as final results.\n\n'
                '- Valid packet loss is retained and does not stop unrelated measurements.\n'
                '- A sustainable rate still requires loss ≤0.01%; zero-loss claims require zero missing packets.\n'
                '- Variant completion counts the supported-size measurement matrix; paired common-load comparisons are tracked separately.\n\n'
                '| Variant | Fully measured supported sizes | Low-load final repetitions |\n'
                '|---|---:|---:|\n' + '\n'.join(rows) + '\n\n'
                f"Current point: `{self.state.get('current')}`.\n\n"
                f"Results: `{self.output}`.\n\n"
                'Raw per-point latency, packet identity bitmaps, NIC counters, perf/CPU data, '
                'metadata and restoration checks are retained. Throughput is a demonstrated '
                'rate; any generator-limited upper range is censored and cannot establish DUT capacity.\n\n'
                f"Last error: `{self.state.get('last_error')}`.\n\n"
                'Preparation and qualification history: '
                '`bench/results/paper-final-20261201/preparation/progress-before-final.md`.\n')
        (ROOT / 'bench/FINAL_RESULTS_PROGRESS.md').write_text(text)

    def point(self, variant, size, rate, phase, repetition, duration=30):
        rate = max(1, min(math.floor(1e11/((size+20)*8)), round(rate)))
        relative = f'{phase}/{variant}/frame-{size}/rate-{rate}/run-{repetition:02d}'
        old = next((p for p in self.state['points'] if p['relative']==relative), None)
        if old:
            point_path = self.output / relative / ('point.json' if old['exitcode']==0 else 'measurement-summary.json')
            if digest(point_path) != old['sha256']:
                raise RuntimeError(f'previous result changed: {point_path}')
            return json.loads(point_path.read_text()), old['classification']
        self.verify()
        if shutil.disk_usage(self.output).free < 25*1024**3:
            raise RuntimeError('less than 25 GiB free; stopping before another point')
        self.state['current'] = relative
        self.update()
        directory = self.output / relative
        directory.parent.mkdir(parents=True, exist_ok=True)
        print(f'{now()} START {relative}', flush=True)
        env = {**os.environ, 'BENCH_CONFIG':str(self.config)}
        with directory.with_suffix('.log').open('a') as stream:
            result = subprocess.run([sys.executable, str(ROOT/'bench/paper/run_point.py'),
                '--variant',variant,'--frame-size',str(size),'--offered-pps',str(rate),
                '--duration',str(duration),'--repetition',str(repetition),
                '--load-label',phase,'--output',str(directory)],
                env=env, stdout=stream, stderr=subprocess.STDOUT)
        # Even rejected generator points must prove cleanup before another run.
        verify_restoration(directory, variant)
        self.verify()
        path = directory / ('point.json' if result.returncode==0 else 'measurement-summary.json')
        if not path.is_file():
            raise RuntimeError(f'point failed without a complete measurement summary: {directory}')
        point = json.loads(path.read_text())
        classification = classify(point)
        if classification=='invalid' or (result.returncode and classification!='generator_censored'):
            raise RuntimeError(f'point failed correctness: {directory}: {point.get("errors")}')
        final = duration==30 and phase!='survey' and classification in ('sustainable','dut_loss')
        record = dict(relative=relative,variant=variant,frame_size=size,phase=phase,
                      repetition=repetition,rate_pps=rate,duration_seconds=duration,
                      classification=classification,exitcode=result.returncode,
                      sha256=digest(path),final=final)
        self.state['points'].append(record)
        self.state['final_points'] += int(final)
        self.update()
        print(f'{now()} {classification.upper()} {relative}; final points={self.state["final_points"]}', flush=True)
        if not getattr(self,'continue_on_loss',False) and phase in ('low-load','latency-50','latency-90','latency-99','common-load'):
            if classification!='sustainable':
                raise RuntimeError(f'latency load is not sustainable: {directory}')
        return point, classification

    def group(self, variant, size, rate, phase):
        return [self.point(variant,size,rate,phase,rep) for rep in range(1,6)]

    def low_load(self):
        # Interleave architectures/sizes across repetitions using a fixed seed.
        if getattr(self,'continue_on_loss',False):
            cases = [(v,s) for v in LATENCY_VARIANTS for s in SIZES if supported(v,s)]
            random.Random(20261202).shuffle(cases)
            for variant,size in cases:
                self.group(variant,size,1000,'low-load')
            return
        for repetition in range(1,6):
            cases = [(v,s) for v in LATENCY_VARIANTS for s in SIZES if supported(v,s)]
            random.Random(20261201+repetition).shuffle(cases)
            for variant,size in cases:
                point,classification = self.point(variant,size,1000,'low-load',repetition)
                if classification!='sustainable' or not point['zero_loss']:
                    raise RuntimeError('low-load phase requires a clean zero-loss point')

    def capacity(self, variant, size):
        key = f'{variant}/{size}'
        if self.state['cases'].get(key,{}).get('complete'):
            return
        line = math.floor(1e11/((size+20)*8))
        surveys = {}
        def survey(rate):
            rate = max(1000, min(line,round(rate)))
            if rate not in surveys:
                surveys[rate] = self.point(variant,size,rate,'survey',1,duration=5)
            return surveys[rate]
        for fraction in (.1,.25,.5,.75,.9,1.):
            survey(line*fraction)
        rate = round(line*.1)
        while not any(c=='sustainable' for p,c in surveys.values()):
            rate = max(1000,rate//2)
            if survey(rate)[1]=='sustainable': break
            if rate==1000:
                if not getattr(self,'continue_on_loss',False):
                    raise RuntimeError(f'no sustainable surveyed rate: {key}')
                group=self.group(variant,size,1000,'capacity-characterization')
                self.state['cases'][key]=dict(complete=valid_group(group),
                    sustainable_offered_pps=None,zero_loss_offered_pps=None,
                    sustainable_status='not demonstrated in bounded search',
                    zero_loss_status='not demonstrated',relative_latency_status='undefined without a confirmed sustainable rate',
                    characterization_offered_pps=1000,finished_utc=now())
                self.update()
                return
        low = max(r for r,(p,c) in surveys.items() if c=='sustainable')
        upper = min((r for r,(p,c) in surveys.items() if r>low and c!='sustainable'),default=line)
        for _ in range(16):
            if upper-low <= max(1,low*.01): break
            middle = (low+upper)//2
            if survey(middle)[1]=='sustainable': low=middle
            else: upper=middle
        # Held-out long measurements, with a predeclared conservative margin.
        candidate = line if low==line else max(1000,round(low*.98))
        sustainable_group = None
        for attempt in range(10):
            group = self.group(variant,size,candidate,'throughput-confirmation')
            if all(c=='sustainable' for p,c in group):
                sustainable_group = group
                break
            candidate = max(1000,round(candidate*.95))
        if sustainable_group is None:
            if not getattr(self,'continue_on_loss',False):
                raise RuntimeError(f'no repeatable sustainable rate after ten confirmations: {key}')
            characterization=self.group(variant,size,1000,'capacity-characterization')
            self.state['cases'][key]=dict(complete=valid_group(characterization),sustainable_offered_pps=None,
                zero_loss_offered_pps=None,sustainable_status='not demonstrated after ten independent candidate groups',
                zero_loss_status='not demonstrated',relative_latency_status='undefined without a confirmed sustainable rate',
                characterization_offered_pps=1000,
                finished_utc=now())
            self.update()
            return
        zero = candidate
        zero_group = sustainable_group
        if not all(p['zero_loss'] for p,c in zero_group):
            zero_attempts=3 if getattr(self,'continue_on_loss',False) else 10
            for attempt in range(zero_attempts):
                zero = max(1000,round(zero*.95))
                zero_group = self.group(variant,size,zero,'zero-loss-confirmation')
                if all(c=='sustainable' and p['zero_loss'] for p,c in zero_group): break
            else:
                if not getattr(self,'continue_on_loss',False):
                    raise RuntimeError(f'no repeatable zero-loss rate: {key}')
                zero=None
        latency_complete=True
        if variant in LATENCY_VARIANTS:
            for percent in (50,90,99):
                latency_complete &= valid_group(self.group(variant,size,candidate*percent/100,f'latency-{percent}'))
        upper_kind = surveys.get(upper,({},'line_rate'))[1]
        self.state['cases'][key] = dict(complete=latency_complete,sustainable_offered_pps=candidate,
            zero_loss_offered_pps=zero,zero_loss_status='confirmed across five repetitions' if zero is not None else 'not demonstrated in bounded search',
            exploratory_lower_pps=low,exploratory_upper_pps=upper,
            exploratory_upper_classification=upper_kind,
            capacity_ceiling_censored=upper_kind=='generator_censored',
            capacity_claim='line rate' if candidate==line else 'demonstrated sustainable rate; exploratory upper bracket retained',
            finished_utc=now())
        self.update()

    def run(self):
        self.prepare()
        if self.continue_on_loss:
            for variant in ('xdp_tx','dpdk_l2fwd'):
                self.capacity(variant,64)
        self.low_load()
        for variant in RUNNERS:
            for size in SIZES:
                if supported(variant,size): self.capacity(variant,size)
        # Paired comparisons at the same absolute packet rate, after capacities.
        for pair in (('combined_manager_native_only','flash_vanilla'),
                     ('combined_manager_onvm_only','upstream_open_netvm')):
            for size in SIZES:
                if not all(supported(v,size) for v in pair): continue
                rates=[self.state['cases'][f'{v}/{size}']['sustainable_offered_pps'] for v in pair]
                if any(rate is None for rate in rates):
                    self.state.setdefault('unavailable_comparisons',[]).append(dict(
                        variants=pair,frame_size=size,reason='common relative rate undefined without both confirmed sustainable rates'))
                    continue
                rate = .9*min(rates)
                for variant in pair: self.group(variant,size,rate,'common-load')
        self.state.update(status='acquisition_complete',current=None)
        self.update()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--config',type=Path,required=True)
    parser.add_argument('--continue-on-loss',action='store_true',
                        help='Record valid packet loss and continue; preserve original manifest with an explicit policy amendment.')
    args=parser.parse_args()
    if os.geteuid()!=0: parser.error('campaign requires the approved root session')
    output,config=args.output.resolve(),args.config.resolve()
    if (ROOT/'bench/results').resolve() not in output.parents:
        parser.error('output must be under repository benchmark results')
    output.mkdir(parents=True,exist_ok=True)
    # One campaign can own the physical testbed at a time.
    with (ROOT/'bench/results/.paper-hardware.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        campaign=Campaign(output,config,args.continue_on_loss)
        try:
            campaign.run()
            return 0
        except Exception as error:
            campaign.state.update(status='stopped_on_error',last_error=str(error))
            campaign.update()
            print(f'CAMPAIGN STOPPED: {error}',file=sys.stderr,flush=True)
            return 1


if __name__=='__main__':
    raise SystemExit(main())
