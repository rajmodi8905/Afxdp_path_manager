#!/usr/bin/env python3
"""Compact, serial non-IPC capacity acquisition: four sizes, three repetitions."""
import argparse
import csv
import fcntl
import json
import math
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'bench/paper'))
from campaign import classify as original_classify, digest, freeze_files, now, save
from run_point import RUNNERS, verify_restoration

SIZES = (64, 128, 512, 1024)
REPETITIONS = (1, 2, 3)
VALID = ('sustainable', 'dut_loss', 'ordering_observation')
METRICS = ('offered_mpps', 'rx_mpps', 'rx_wire_gbps', 'loss_pct',
           'latency_p50_us', 'latency_p95_us', 'latency_p99_us', 'latency_p999_us',
           'cycles_per_packet', 'cache_misses_per_packet', 'active_core_equivalents',
           'dut_budget_utilization_pct', 'out_of_order_packets')


def classify(point):
    kind=original_classify(point)
    if kind in ('sustainable','dut_loss') and point.get('ordering_preserved') is False:
        return 'ordering_observation'
    return kind


def plan():
    return [(variant, size, repetition) for variant in RUNNERS
            for size in SIZES for repetition in REPETITIONS]


def group_complete(records):
    return len(records) == 3 and len({r.get('rate_pps') for r in records}) == 1 and {r['repetition'] for r in records} == set(REPETITIONS) and all(
        r['classification'] in VALID and r['duration_seconds'] == 30 for r in records)


def next_rate(point, rate):
    # Source/collector errors cannot establish DUT capacity. Leave headroom to
    # make the held-out long runs meet their target; do not back off DUT loss.
    actual = point.get('offered_mpps', 0)*1e6
    return max(1000, math.floor(min(rate*.8, actual*.8)))


def summarize(points):
    result = {}
    for metric in METRICS:
        values = [p.get(metric) for p in points]
        if all(isinstance(v, (int, float)) and math.isfinite(v) for v in values):
            result[metric] = dict(median=statistics.median(values), min=min(values), max=max(values))
        else:
            result[metric] = dict(median=None, min=None, max=None)
    return result


class CapacityCampaign:
    def __init__(self, output, profiles):
        self.output, self.profiles = output, profiles
        self.status_path = output/'campaign-status.json'
        self.manifest_path = output/'acquisition-manifest.json'
        self.state = json.loads(self.status_path.read_text()) if self.status_path.exists() else dict(
            schema_version=1, started_utc=now(), status='preparing', profiles={v:str(p) for v,p in profiles.items()},
            points=[], cases={}, completed_variants=[], final_points=0, current=None)
        if self.state['profiles'] != {v:str(p) for v,p in profiles.items()}:
            raise RuntimeError('profile mismatch on resume')
        self.manifest = json.loads(self.manifest_path.read_text()) if self.manifest_path.exists() else None
        amendment_path=output/'protocol-amendment-ordering.json'
        self.amendment=json.loads(amendment_path.read_text()) if amendment_path.exists() else None
        nf_path=output/'protocol-amendment-nf-count.json'
        self.nf_amendment=json.loads(nf_path.read_text()) if nf_path.exists() else None

    def prepare(self):
        if self.manifest is None:
            # Initialization/correctness must be qualified at both size endpoints
            # before any final acquisition is frozen or started.
            qualification_evidence=[]
            for variant,profile in self.profiles.items():
                for size in (64,1024):
                    relative=f'{variant}-{profile.stem}-{size}'
                    directory=self.output/'qualification'/relative
                    point=json.loads((directory/'point.json').read_text())
                    flows=json.loads((directory/'generator/flow-results.json').read_text())
                    metadata=json.loads((directory/'metadata.json').read_text())
                    if metadata['generator_binary_sha256']!=digest(ROOT/'bench/generator/capacitygen/build/bench_capacitygen'):
                        raise RuntimeError(f'endpoint qualification used a different generator: {directory}')
                    pause=json.loads((directory/'raw/paper-pause-counters.json').read_text())
                    if any(value for counters in pause.values() for value in counters.values()):
                        raise RuntimeError(f'endpoint qualification had PAUSE traffic: {directory}')
                    if not (point['correctness_pass'] and point['generator_rate_pass'] and point['cleanup_verified']
                            and len(flows)==56 and all(f['received_packets'] for f in flows)):
                        raise RuntimeError(f'missing valid endpoint qualification: {directory}')
                    if variant in ('xdp_tx','flash_vanilla'):
                        if json.loads((directory/'raw/queue-balance-check.json').read_text())['passed'] is not True:
                            raise RuntimeError(f'missing balanced hardware queue qualification: {directory}')
                    qualification_evidence.append(dict(directory=str(directory.resolve()),
                        point_sha256=digest(directory/'point.json')))
            hashes = freeze_files(next(iter(self.profiles.values())))
            sources = [Path(__file__), ROOT/'bench/efficiency/collect.py',
                       ROOT/'bench/common/bench_packet.h', *self.profiles.values(),
                       self.output/'preparation/flash-profile-selection.json']
            for directory in ('bench/capacity', 'bench/generator/capacitygen'):
                sources += [p for p in (ROOT/directory).rglob('*') if p.is_file() and '__pycache__' not in p.parts]
            for path in sources:
                hashes[str(path.resolve())] = digest(path)
            self.manifest = dict(schema_version=1, created_utc=now(), sha256=hashes,
                endpoint_qualifications=qualification_evidence,
                variants=list(RUNNERS), frame_sizes=list(SIZES), repetitions=3,
                duration_seconds=30, warmup_seconds=5, final_points_planned=84,
                generator='custom sequenced DPDK 20.05 generator, 11 queues, 56 Ethernet flows',
                cpu_budget=dict(dut='24-31', generator='1-23', controller='0'),
                cpu_accounting='MPERF/TSC C0 residency; raw proc/stat snapshots retained separately',
                flow_control='Global PAUSE RX/TX disabled on all four benchmark ports; readback after initialization, zero physical PAUSE deltas, exact original settings restored per point.',
                datapath_changes=False, excluded='direct AF_XDP/DPDK IPC',
                calibration='At most four five-second source qualifications per case; start at wire rate, back off only generator failures/under-rate by 20%. DUT loss is retained.',
                final_policy='Three independent 30-second runs at the highest qualified source rate, with 2% source headroom except qualified wire rate. No loss-free maximum or RFC2544 certification is claimed.',
                long_run_retry='At most one group replacement after generator censoring, at 80% of the lowest actual offered rate. Preserve every attempt. Never count censored attempts as final.',
                latency='Delivered-packet generator round trip / whole physical path, deterministic sequence sampling. Loss reported alongside tails; KNI includes external DPDK recirculation.',
                capacity='Observed forwarding under maximum qualified offered load for this implementation; generator-limited upper ranges are censored.')
            save(self.manifest_path, self.manifest)
            with tarfile.open(self.output/'acquisition-inputs.tar.gz', 'w:gz') as archive:
                for path in hashes:
                    archive.add(path, arcname=str(Path(path).relative_to(ROOT)), recursive=False)
            with (self.output/'workspace-changes.patch').open('w') as stream:
                subprocess.run(['git', 'diff', '--binary'], cwd=ROOT, stdout=stream, check=True)
        self.verify()
        self.state.update(status='running', worker_pid=os.getpid(), last_error=None)
        self.update()

    def verify(self):
        overrides={}
        if self.amendment:
            if self.amendment['original_manifest_sha256']!=digest(self.manifest_path):
                raise RuntimeError('original acquisition manifest changed after amendment')
            allowed={str((ROOT/path).resolve()) for path in (
                'bench/capacity/campaign.py','bench/capacity/README.md','bench/paper/measure_point.py')}
            overrides=self.amendment['sha256']
            if set(overrides)!=allowed:raise RuntimeError('unexpected acquisition input amendment')
        if self.nf_amendment:
            amendment=self.nf_amendment
            if amendment['original_manifest_sha256']!=digest(self.manifest_path):
                raise RuntimeError('original acquisition manifest changed after NF amendment')
            allowed={str((ROOT/path).resolve()) for path in (
                'bench/capacity/campaign.py','bench/capacity/README.md',
                'bench/capacity/capacity_support.py','bench/paper/measure_point.py',
                'bench/manager/native_only/run.sh')}
            if set(amendment['sha256'])!=allowed:raise RuntimeError('unexpected NF amendment inputs')
            if amendment['nf_counts']['combined_manager_native_only']!=2:
                raise RuntimeError('native NF amendment must specify two NFs')
            overrides.update(amendment['sha256'])
            if {e['frame_size'] for e in amendment['endpoint_qualifications']}!={64,1024} or len(amendment['endpoint_qualifications'])!=2:
                raise RuntimeError('two-NF qualification must cover both size endpoints')
            for evidence in amendment['endpoint_qualifications']:
                path=Path(evidence['directory'])/'point.json'
                p=json.loads(path.read_text())
                if digest(path)!=evidence['point_sha256'] or p.get('frame_size')!=evidence['frame_size'] or p.get('nf_count')!=2 or not all(
                    p.get(k) is True for k in ('correctness_pass','generator_rate_pass','cleanup_verified')):
                    raise RuntimeError(f'invalid two-NF qualification: {path}')
        for path, expected in self.manifest['sha256'].items():
            expected=overrides.get(path,expected)
            if not Path(path).is_file() or digest(path) != expected:
                raise RuntimeError(f'frozen acquisition input changed: {path}')

    def update(self):
        self.state['updated_utc'] = now()
        self.state['nf_counts']={v:(2 if self.nf_amendment else 1) if v=='combined_manager_native_only'
            else {'xdp_tx':0,'dpdk_l2fwd':0,'flash_vanilla':1,'combined_manager_onvm_only':2,
                  'upstream_open_netvm':2,'kni_physical_recirculation':4}[v] for v in RUNNERS}
        completed = [v for v in RUNNERS if all(self.state['cases'].get(f'{v}/{s}', {}).get('complete') for s in SIZES)]
        self.state['completed_variants'] = completed
        self.state['final_points'] = sum(3 for c in self.state['cases'].values() if c.get('complete'))
        save(self.status_path, self.state)
        rows = []
        for v in RUNNERS:
            count = sum(self.state['cases'].get(f'{v}/{s}', {}).get('complete', False) for s in SIZES)
            audited = sum(p['variant']==v and p['phase']=='final' and p['classification'] in VALID for p in self.state['points'])
            rows.append(f'| {v} | {count}/4 | {audited} |')
        tracker = ('# Final paper benchmark progress\n\n'
            f"Updated UTC: {self.state['updated_utc']}. Status: **{self.state['status']}**.\n\n"
            f"- Completed variants: **{len(completed)}/7**.\n"
            f"- Completed final matrix: **{self.state['final_points']}/84 repetitions**.\n"
            f"- Audited 30-second runs: **{sum(p['phase']=='final' and p['classification'] in VALID for p in self.state['points'])}** (includes partial or replaced groups).\n"
            '- Sizes: **64, 128, 512, 1024 bytes** including Ethernet FCS; three 30-second repetitions each.\n'
            '- Maximum supported configuration per module, without datapath changes. KNI included; direct IPC excluded.\n'
            f"- Native manager: **{self.state['nf_counts']['combined_manager_native_only']} NFs**; FLASH: **1 NF (stock kernel)**; compatibility/original OpenNetVM: **2 NFs**.\n"
            '- Valid DUT loss is retained. Source/collector failures never establish DUT capacity.\n'
            '- Packet reordering is reported separately from loss; malformed/duplicate frames remain invalid.\n'
            '- Ethernet PAUSE disabled during acquisition; original port settings restored after every point.\n'
            '- Qualification and calibration do not count as final repetitions. Rejected attempts remain in raw results.\n\n'
            '| Variant | Completed sizes | Audited long runs (including replaced groups) |\n|---|---:|---:|\n'
            + '\n'.join(rows) + '\n\n'
            f"Current: `{self.state.get('current')}`.\n\nResults: `{self.output}`.\n\n"
            f"Last error: `{self.state.get('last_error')}`.\n\n"
            'The prior single-queue campaign at `bench/results/paper-final-20261201/` is superseded and excluded from this matrix. No packages have been installed by the benchmark agent.\n')
        tracker += ('\nEarlier `capacity-max-20261201` and `capacity-max-20261201-v2` attempts are preserved separately. '
                    'They do not count toward the no-PAUSE matrix because steering or link backpressure affected their offered loads.\n')
        if self.nf_amendment:
            tracker+='\nThe user selected two native NFs. Earlier one-NF native points are preserved but excluded; unchanged configurations retain their completed results. See `protocol-amendment-nf-count.json`.\n'
        (ROOT/'bench/FINAL_RESULTS_PROGRESS.md').write_text(tracker)
        self.export()

    def export(self):
        rows=[]; summary=[]
        for record in self.state['points']:
            row={k:record[k] for k in ('variant','frame_size','phase','repetition','rate_pps','classification','relative')}
            row.update({k:record['result'].get(k) for k in METRICS})
            row.update({k:record['result'].get(k) for k in ('dut_queues','generator_queues','traffic_flows')})
            row['nf_count']=record['result'].get('nf_count',self.state['nf_counts'][record['variant']])
            rows.append(row)
        if rows:
            with (self.output/'all-points.csv').open('w') as stream:
                writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
        for key,case in self.state['cases'].items():
            if not case.get('complete'):continue
            variant,size=key.split('/')
            row=dict(variant=variant,frame_size=int(size),repetitions=3,
                     nf_count=self.state['nf_counts'][variant],
                     dut_queues=int(json.loads((self.output/case['repetitions'][0]/'point.json').read_text())['dut_queues']),
                     offered_pps=case['rate_pps'],all_zero_loss=case['all_zero_loss'],
                     all_ordered=case['all_ordered'],
                     all_sustainable=case['all_sustainable'],generator_upper_range_censored=case['generator_upper_range_censored'])
            for metric,stats in case['summary'].items():
                row.update({metric+'_'+stat:value for stat,value in stats.items()})
            summary.append(row)
        if summary:
            with (self.output/'three-run-summary.csv').open('w') as stream:
                writer=csv.DictWriter(stream,fieldnames=list(summary[0]));writer.writeheader();writer.writerows(summary)

    def point(self,variant,size,rate,phase,repetition,duration):
        rate=max(1000,min(math.floor(1e11/((size+20)*8)),round(rate)))
        relative=f'{phase}/{variant}/frame-{size}/rate-{rate}/run-{repetition:02d}'
        if self.nf_amendment and variant=='combined_manager_native_only':
            relative=f'{phase}/{variant}/nf-2/frame-{size}/rate-{rate}/run-{repetition:02d}'
        previous=next((r for r in self.state['points'] if r['relative']==relative),None)
        if previous:
            if digest(self.output/relative/previous['result_file']) != previous['sha256']:
                raise RuntimeError(f'previous measurement changed: {relative}')
            return previous
        self.verify()
        if shutil.disk_usage(self.output).free<25*1024**3:raise RuntimeError('less than 25 GiB free')
        directory=self.output/relative
        if directory.exists():raise RuntimeError(f'unrecorded attempted point requires audit before resume: {directory}')
        directory.parent.mkdir(parents=True,exist_ok=True)
        self.state['current']=relative;self.update()
        print(f'{now()} START {relative}',flush=True)
        env={**os.environ,'BENCH_CAPACITY_MODE':'1','BENCH_CONFIG':str(self.profiles[variant])}
        env['BENCH_NATIVE_NFS']='2' if self.nf_amendment else '1'
        with directory.with_suffix('.log').open('w') as stream:
            status=subprocess.run([sys.executable,str(ROOT/'bench/paper/run_point.py'),
                '--variant',variant,'--frame-size',str(size),'--offered-pps',str(rate),
                '--duration',str(duration),'--repetition',str(repetition),'--load-label',phase,
                '--output',str(directory)],env=env,stdout=stream,stderr=subprocess.STDOUT).returncode
        verify_restoration(directory,variant)
        self.verify()
        name='point.json' if status==0 else 'measurement-summary.json'
        path=directory/name
        if not path.is_file():raise RuntimeError(f'point failed without complete summary: {relative}')
        result=json.loads(path.read_text());kind=classify(result)
        if self.nf_amendment and variant=='combined_manager_native_only' and result.get('nf_count')!=2:
            raise RuntimeError(f'native point does not prove two NF hops: {relative}')
        if kind=='invalid' or (status and kind!='generator_censored'):
            raise RuntimeError(f'correctness failure: {relative}: {result.get("errors")}')
        record=dict(relative=relative,variant=variant,frame_size=size,phase=phase,
                    repetition=repetition,rate_pps=rate,duration_seconds=duration,
                    classification=kind,exitcode=status,result_file=name,sha256=digest(path),result=result)
        self.state['points'].append(record);self.update()
        print(f'{now()} {kind.upper()} {relative}; offered={result["offered_mpps"]:.3f} Mpps rx={result["rx_mpps"]:.3f} Mpps loss={result["loss_pct"]:.4f}%',flush=True)
        return record

    def case(self,variant,size):
        key=f'{variant}/{size}'
        if self.state['cases'].get(key,{}).get('complete'):return
        line=math.floor(1e11/((size+20)*8));rate=line;probes=[]
        qualified=None
        for attempt in range(1,5):
            record=self.point(variant,size,rate,'calibration',attempt,5);probes.append(record)
            if record['classification'] in VALID:
                qualified=record;break
            new=next_rate(record['result'],rate)
            if new>=rate:break
            rate=new
        if qualified is None:
            self.state['cases'][key]=dict(complete=False,reason='generator did not qualify within four short attempts')
            self.update();return
        candidate=rate if rate==line else max(1000,math.floor(rate*.98))
        chosen=[]
        for attempt in range(2):
            chosen=[]
            for rep in REPETITIONS:
                record=self.point(variant,size,candidate,'final',rep,30);chosen.append(record)
                if record['classification']=='generator_censored':break
            if group_complete(chosen):break
            candidate=next_rate(min(chosen,key=lambda r:r['result']['offered_mpps'])['result'],candidate)
        complete=group_complete(chosen)
        self.state['cases'][key]=dict(complete=complete,rate_pps=chosen[0]['rate_pps'],
            repetitions=[r['relative'] for r in chosen],
            generator_upper_range_censored=any(r['classification']=='generator_censored' for r in probes),
            all_sustainable=complete and all(r['classification']=='sustainable' for r in chosen),
            all_zero_loss=complete and all(r['result']['zero_loss'] for r in chosen),
            all_ordered=complete and all(r['result'].get('ordering_preserved',True) for r in chosen),
            summary=summarize([r['result'] for r in chosen]) if complete else None,
            capacity_claim='observed forwarding at maximum qualified offered load; no independently proven loss-free maximum',
            finished_utc=now())
        self.update()

    def run(self):
        self.prepare()
        try:
            # Keep all variants represented early, then complete larger sizes.
            for size in SIZES:
                for variant in RUNNERS:self.case(variant,size)
            self.state.update(status='complete' if len(self.state['completed_variants'])==7 else 'incomplete',current=None)
        except BaseException as error:
            self.state.update(status='stopped',last_error=f'{type(error).__name__}: {error}')
            self.update();raise
        self.update()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--flash-profile',choices=('flash-4q.env','flash-7q.env','flash-8q.env'),required=True)
    parser.add_argument('--plan',action='store_true')
    args=parser.parse_args();base=args.output.resolve()
    profiles={v:base/'preparation'/('xdp-8q.env' if v=='xdp_tx' else args.flash_profile if v=='flash_vanilla' else 'single-queue-limit.env') for v in RUNNERS}
    if args.plan:
        print(json.dumps(dict(final_points=len(plan()),sizes=SIZES,repetitions=3,profiles={v:str(p) for v,p in profiles.items()}),indent=2));return
    if os.geteuid()!=0:parser.error('hardware acquisition requires root')
    os.sched_setaffinity(0,{0})
    if (ROOT/'bench/results').resolve() not in base.parents:parser.error('output must be below bench/results')
    base.mkdir(parents=True,exist_ok=True)
    with (ROOT/'bench/results/.paper-hardware.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        CapacityCampaign(base,profiles).run()


if __name__=='__main__':main()
