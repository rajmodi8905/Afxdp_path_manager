#!/usr/bin/env python3
"""Serial acquisition of the newer native/ONVM manager and matched IPC/KNI."""
import argparse
import csv
import datetime as dt
import fcntl
import gzip
import hashlib
import json
import os
from pathlib import Path
import signal
import statistics
import subprocess
import sys
import tarfile

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'bench/paper'))
from run_point import verify_restoration
import importlib.util
spec=importlib.util.spec_from_file_location('capacity_acquisition',ROOT/'bench/capacity/campaign.py')
capacity=importlib.util.module_from_spec(spec);spec.loader.exec_module(capacity)

SIZES=(64,128,512,1024)
NATIVE='combined_manager_native_only'
ONVM='combined_manager_onvm_only'
IPC='zero_copy_ipc_o2a'
KNI='kni_physical_recirculation'
VARIANTS=(NATIVE,ONVM,IPC,KNI)
VALID=('sustainable','dut_loss','ordering_observation')
METRICS=(*capacity.METRICS,'context_switches_per_million_packets')
STOP=False

def now():return dt.datetime.now(dt.timezone.utc).isoformat()
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def save(path,value):
    temporary=path.with_name(path.name+'.pending');temporary.write_text(json.dumps(value,indent=2,sort_keys=True)+'\n');temporary.replace(path)
def request_stop(signum,frame):
    global STOP
    STOP=True

class Campaign:
    def __init__(self,base,resume):
        self.base=base;self.inputs=base/'inputs'
        self.old=json.loads((ROOT/'bench/results/capacity-nopause-20261201/campaign-status.json').read_text())
        self.impl=Path('/home/raj.modi/zc_bench')
        self.commit='be49d2e4dc75ae4f81c9fae53ecd123c04c1b728'
        if resume:
            self.state=json.loads((base/'campaign-status.json').read_text())
            self.manifest=json.loads((self.inputs/'acquisition-manifest.json').read_text())
            self.verify()
            self.state.update(status='running',worker_pid=os.getpid(),error=None)
        else:
            if (base/'campaign-status.json').exists():raise RuntimeError('use --resume for an existing campaign')
            tracked=subprocess.check_output(['git','-C',str(ROOT),'ls-files','bench'],text=True).splitlines()
            paths=[ROOT/p for p in tracked if Path(p).suffix in ('.py','.sh','.c','.h','.env') and '/published/' not in p]
            paths += list((ROOT/'bench/zerocopy').glob('*.py'))+[ROOT/'bench/tests/test_zero_copy_benchmark.py']
            paths += [p for p in self.inputs.iterdir() if p.is_file()]
            paths += [self.impl/'examples/simple_forward/build/simple_forward',self.impl/'examples/bridge/build/bridge',
                ROOT/'bench/.build/kni_bridge/source/kernel/linux/kni/rte_kni.ko',
                ROOT/'bench/baselines/kni_nic/build/kni_nic',ROOT/'bench/baselines/kni_nic/reflector_loader',
                ROOT/'bench/baselines/kni_nic/kni_reflector_kern.o']
            paths=[p.resolve() for p in paths if p.is_file()]
            self.manifest=dict(created_utc=now(),sha256={str(p):sha(p) for p in paths},implementation_root=str(self.impl),implementation_commit=self.commit)
            save(self.inputs/'acquisition-manifest.json',self.manifest)
            with tarfile.open(self.inputs/'measurement-inputs.tar.gz','w:gz') as archive:
                for p in sorted(set(paths)):archive.add(p,arcname=str(p).lstrip('/'),recursive=False)
            with gzip.open(self.inputs/'implementation-source.tar.gz','wb') as target:
                process=subprocess.Popen(['git','-C',str(self.impl),'archive',self.commit],stdout=subprocess.PIPE)
                for block in iter(lambda:process.stdout.read(1024*1024),b''):target.write(block)
                if process.wait():raise RuntimeError('implementation source archive failed')
            self.state=dict(status='running',started_utc=now(),worker_pid=os.getpid(),current=None,error=None,runs=[],cases={},qualifications=[])
            save(self.inputs/'protocol.json',dict(variants=VARIANTS,frame_sizes=SIZES,repetitions=3,duration_seconds=30,warmup_seconds=5,
                native_nfs=2,onvm_nfs=2,ipc_nf_hops=4,kni_logical_nf_hops=4,dut_queues=1,
                standalone=dict(dut_cpus='24-31',generator_cpus='1-23',generator_queues=11,generator_master=23),
                paired=dict(dut_cpus='23-31',generator_cpus='1-22',generator_queues=10,generator_master=22,generator_reassigned_tx_worker='queue6: CPU22 to CPU11',active_dut_irq_cpu=23,eal_initialization_cpu=24),
                load_policy='Standalone starts at previous case rates. IPC/KNI use a common source-qualified offered rate. Valid DUT loss/reordering retained; source/collector failures trigger common 20% backoff and a fresh three-run group. All attempts preserved.',
                kernel_policy='No kernel patches or installations; existing compatible KNI module only.'))
        self.export()

    def verify(self):
        for path,digest in self.manifest['sha256'].items():
            if sha(path)!=digest:raise RuntimeError('frozen acquisition input changed: '+path)
        if subprocess.check_output(['git','-C',str(self.impl),'rev-parse','HEAD'],text=True).strip()!=self.commit:
            raise RuntimeError('implementation checkout changed')

    def export(self):
        rows=[];counts={v:0 for v in VARIANTS}
        for key,case in self.state['cases'].items():
            if not case.get('complete'):continue
            points=[r['result'] for r in case['selected']]
            assert len(points)==3
            row=dict(variant=case['variant'],frame_size=case['frame_size'],nf_hops=2 if case['variant'] in (NATIVE,ONVM) else 4,
                dut_queues=1,dut_cpu_budget=9 if case['variant'] in (IPC,KNI) else 8,
                generator_queues=10 if case['variant'] in (IPC,KNI) else 11,repetitions=3,requested_offered_pps=case['rate_pps'],
                implementation_commit=self.commit,all_runs_zero_loss=all(p['zero_loss'] for p in points),
                all_runs_ordered=all(p['ordering_preserved'] for p in points),all_runs_sustainable=all(p['sustainable'] for p in points))
            for metric in METRICS:
                values=[p.get(metric) for p in points]
                if all(v is not None for v in values):
                    row.update({metric+'_median':statistics.median(values),metric+'_minimum':min(values),metric+'_maximum':max(values)})
                else:row.update({metric+'_median':None,metric+'_minimum':None,metric+'_maximum':None})
            rows.append(row);counts[case['variant']]+=3
        if rows:
            temporary=self.base/'final-results.csv.pending'
            with temporary.open('w') as stream:
                writer=csv.DictWriter(stream,fieldnames=list(rows[0]),lineterminator='\n');writer.writeheader();writer.writerows(rows)
            temporary.replace(self.base/'final-results.csv')
        self.state.update(updated_utc=now(),completed_final_runs=sum(counts.values()),completed_variants=[v for v in VARIANTS if counts[v]==12])
        save(self.base/'campaign-status.json',self.state)
        lines=['# New zero-copy manager benchmark progress','',f'Updated UTC: {self.state["updated_utc"]}. Status: **{self.state["status"]}**.','',
            f'Final measurements in complete three-run groups: **{sum(counts.values())}/48**.','']
        lines += [f'- `{v}`: **{counts[v]}/12**, {counts[v]//3}/4 sizes complete.' for v in VARIANTS]
        lines += ['',f'Current: `{self.state.get("current")}`.',f'Error: `{self.state.get("error")}`.','',
            'Four sizes: 64/128/512/1024 bytes including FCS. Three 30-second runs per case after five-second warmups. '
            'Qualification/calibration and rejected attempts do not count as final runs. All manager paths use the frozen be49d2e implementation.','',
            f'Results: `{self.base}`.']
        (ROOT/'bench/ZERO_COPY_MANAGER_PROGRESS.md').write_text('\n'.join(lines)+'\n')
        (ROOT/'bench/IPC_KNI_PROGRESS.md').write_text('# Zero-copy IPC versus KNI progress\n\n'+
            f'Campaign status: **{self.state["status"]}**. Zero-copy IPC: **{counts[IPC]}/12** final runs. '
            f'New paired KNI: **{counts[KNI]}/12** final runs.\n\n'+
            'See [complete manager campaign progress](ZERO_COPY_MANAGER_PROGRESS.md).\n\n'+f'Results: `{self.base}`.\n')

    def point(self,variant,size,rate,phase,rep,group=1):
        if STOP:raise InterruptedError('Stop requested; the preceding point restored host state.')
        self.verify();duration=30 if phase=='final' else 5
        relative=f'{phase}/{variant}/frame-{size}/group-{group:02d}-rate-{rate}/run-{rep:02d}'
        existing=next((r for r in self.state['runs'] if r['relative']==relative),None)
        if existing:return existing
        out=self.base/relative;out.parent.mkdir(parents=True,exist_ok=True)
        self.state['current']=relative;self.export();print(now(),'START',relative,flush=True)
        paired=variant in (IPC,KNI)
        env={**os.environ,'BENCH_CAPACITY_MODE':'1','BENCH_REQUIRE_ZERO_COPY_AUDIT':'1','BENCH_NATIVE_NFS':'2',
            'BENCH_MANAGER_BINARY':str(self.inputs/'onvm_mgr_combined'),'BENCH_BPF_OBJECT':str(self.inputs/'af_xdp_kern.o'),
            'BENCH_CAPACITY_GENERATOR':str(self.inputs/'bench_capacitygen'),'BENCH_IMPLEMENTATION_ROOT':str(self.impl),
            'BENCH_CONFIG':str(self.inputs/('paired.env' if paired else 'standalone.env'))}
        if paired:env['BENCH_PAIRED_IRQ_CPU']='23'
        with out.with_suffix('.log').open('w') as log:
            result=subprocess.run([sys.executable,str(ROOT/'bench/paper/run_point.py'),'--variant',variant,
                '--frame-size',str(size),'--offered-pps',str(rate),'--duration',str(duration),'--repetition',str(rep),
                '--load-label','new-zero-copy-'+phase,'--output',str(out)],env=env,stdout=log,stderr=subprocess.STDOUT)
        verify_restoration(out,variant);self.verify()
        path=out/('point.json' if result.returncode==0 else 'measurement-summary.json')
        if not path.exists():raise RuntimeError('point failed before producing measurements: '+relative)
        p=json.loads(path.read_text());classification=capacity.classify(p)
        r=dict(relative=relative,variant=variant,frame_size=size,rate_pps=rate,phase=phase,repetition=rep,group=group,
            duration_seconds=duration,classification=classification,result=p,result_sha256=sha(path))
        self.state['runs'].append(r);self.export()
        print(now(),classification,relative,'offered',round(p['offered_mpps'],5),'forwarded',round(p['rx_mpps'],5),'loss',round(p['loss_pct'],5),flush=True)
        if classification=='invalid' or (result.returncode and classification!='generator_censored'):
            raise RuntimeError('invalid measurement '+relative+': '+str(p['errors']))
        meta=json.loads((out/'metadata.json').read_text())
        if meta.get('implementation_git_sha')!=self.commit:raise RuntimeError('wrong implementation in metadata')
        manager=[e for e in meta['running_dut_executables'] if e['path']==str(self.inputs/'onvm_mgr_combined')]
        if len(manager)!=1 or manager[0]['sha256']!=self.manifest['sha256'][str(self.inputs/'onvm_mgr_combined')]:
            raise RuntimeError('wrong manager binary was measured')
        return r

    def finish_case(self,variant,size,rate,records):
        assert len(records)==3 and {r['repetition'] for r in records}=={1,2,3} and all(r['classification'] in VALID for r in records)
        self.state['cases'][f'{variant}/{size}']=dict(complete=True,variant=variant,frame_size=size,rate_pps=rate,selected=records)
        self.export()

    def run(self):
        for variant in VARIANTS:
            for size in (64,1024):
                key=f'{variant}/{size}'
                if key in self.state['qualifications']:continue
                r=self.point(variant,size,56000,'qualification',1)
                if r['classification'] not in VALID or r['result']['loss_pct']>.01:
                    raise RuntimeError('low-rate qualification did not pass: '+key)
                self.state['qualifications'].append(key);self.export()
        for variant in (NATIVE,ONVM):
            for size in SIZES:
                if self.state['cases'].get(f'{variant}/{size}',{}).get('complete'):continue
                self.acquire((variant,),size,self.old['cases'][f'{variant}/{size}']['rate_pps'])
        for size in SIZES:
            if all(self.state['cases'].get(f'{v}/{size}',{}).get('complete') for v in (IPC,KNI)):continue
            self.acquire((IPC,KNI),size,self.old['cases'][f'{KNI}/{size}']['rate_pps'])
        self.state.update(status='complete',current=None,finished_utc=now());self.export()

    def acquire(self,variants,size,initial):
        rate=initial
        for group in (1,2,3):
            failed=None
            for variant in variants:
                trial=self.point(variant,size,rate,'calibration',1,group)
                if trial['classification'] not in VALID:failed=trial;break
            selected={v:[] for v in variants}
            if failed is None:
                for rep in (1,2,3):
                    for variant in variants:
                        r=self.point(variant,size,rate,'final',rep,group)
                        if r['classification'] not in VALID:failed=r;break
                        selected[variant].append(r)
                    if failed:break
            if failed is None:
                for variant in variants:self.finish_case(variant,size,rate,selected[variant])
                return
            rate=max(1,int(min(rate,failed['result']['offered_mpps']*1e6)*.8))
            print(now(),'SOURCE BACKOFF',variants,size,'next_pps',rate,flush=True)
        raise RuntimeError('source/collector qualification exhausted for '+str((variants,size)))

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--base',type=Path,required=True);parser.add_argument('--resume',action='store_true')
    args=parser.parse_args()
    if os.geteuid()!=0:parser.error('requires approved hardware privilege')
    base=args.base.resolve()
    if (ROOT/'bench/results').resolve() not in base.parents or not (base/'inputs/initial-binaries.json').exists():parser.error('use the prepared campaign directory')
    os.sched_setaffinity(0,{0});signal.signal(signal.SIGTERM,request_stop);signal.signal(signal.SIGINT,request_stop)
    with (ROOT/'bench/results/.paper-hardware.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        worker=Campaign(base,args.resume)
        try:worker.run()
        except BaseException as error:
            worker.state.update(status='stopped' if STOP else 'incomplete',current=None,error=str(error));worker.export();raise

if __name__=='__main__':main()
