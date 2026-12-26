#!/usr/bin/env python3
"""Bounded cache-informed native size screening and low-loss confirmation."""
import argparse
import csv
import datetime as dt
import fcntl
import hashlib
import io
import json
import math
import os
from pathlib import Path
import random
import signal
import statistics
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'bench/paper'))
from campaign import classify
from run_point import verify_restoration
from flash_settings_repeat import summarize

VARIANT='combined_manager_native_only'
SIZES=(64,128,512,1024)
VALID=('sustainable','dut_loss','ordering_observation')
PROFILE_PATH=ROOT/'bench/.build/native-size-tuning-v2-20261202/profiles.json'
STOP=False

def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def now():return dt.datetime.now(dt.timezone.utc).isoformat()
def save(path,value):
    temp=path.with_name(path.name+'.pending');temp.write_text(json.dumps(value,indent=2,sort_keys=True)+'\n');temp.replace(path)
def stop(signum,frame):
    global STOP
    STOP=True

def table(path,rows):
    if not rows:return
    out=io.StringIO();writer=csv.DictWriter(out,fieldnames=list(rows[0]),lineterminator='\n')
    writer.writeheader();writer.writerows(rows);path.write_text(out.getvalue())

def acceptable(point):
    return (point['correctness_pass'] and point['generator_rate_pass'] and
            point['cleanup_verified'] and point['loss_pct']<=.01 and point['ordering_preserved'])

def rank(records,profiles):
    rows=[]
    for profile in profiles:
        row=dict(profile=profile)
        for size in (64,1024):
            points=[r['point'] for r in records if r['phase']=='screen' and r['profile']==profile and
                    r['frame_size']==size and r['classification'] in VALID]
            if len(points)!=2:break
            for key in ('rx_mpps','loss_pct','cache_misses_per_packet','cycles_per_packet'):
                row[f'{key}_{size}']=statistics.median(p[key] for p in points)
        else:
            row['score_mpps']=math.sqrt(row['rx_mpps_64']*row['rx_mpps_1024']);rows.append(row)
    return sorted(rows,key=lambda r:r['score_mpps'],reverse=True)

class Campaign:
    def __init__(self,base):
        self.base=base;self.profiles=json.loads(PROFILE_PATH.read_text())
        self.state=json.loads((base/'status.json').read_text()) if (base/'status.json').exists() else dict(
            status='preparing',started_utc=now(),runs=[],confirmations={},current=None,error=None)
        self.manifest=json.loads((base/'inputs.json').read_text()) if (base/'inputs.json').exists() else None

    def prepare(self):
        if self.manifest is None:
            self.base.mkdir(parents=True,exist_ok=True)
            source=ROOT/'bench/results/capacity-nopause-20261201/preparation/single-queue-limit.env'
            (self.base/'native.env').write_bytes(source.read_bytes())
            old=json.loads((ROOT/'bench/results/capacity-nopause-20261201/acquisition-manifest.json').read_text())
            paths=[Path(p) for p in old['sha256'] if Path(p).is_file()]
            paths += [PROFILE_PATH,Path(__file__),ROOT/'bench/tuning/build_size_profiles.py',
                      ROOT/'bench/tuning/flash_settings_repeat.py',self.base/'native.env']
            paths += [Path(p['binary']) for p in self.profiles.values()]
            self.manifest=dict(created_utc=now(),input_sha256={str(p.resolve()):sha(p) for p in paths},
                profiles=self.profiles,native_nfs=2,native_queues=1,dut_cpus='24-31',
                policy='Sizes and batching only; same datapath/core mapping, vanilla kernel and NIC hardware ring/coalescing settings.',
                screening='Two independent 8-second trials at 8 Mpps for 64/1024 bytes; seeded profile order. Rank geometric mean forwarding. Not final results.',
                confirmation='At most four 8-second low-loss rate probes, then three independent 30-second runs at 98% of highest demonstrated probe rate. At most one 15% backoff group. Report source limits, loss and ordering.',
                loss_threshold_pct=.01)
            save(self.base/'inputs.json',self.manifest)
            hardware={}
            for label,command in [('lscpu',['lscpu','--json']),('caches',['lscpu','--caches']),('numa',['numactl','--hardware']),
                ('nic_rings',['ethtool','-g','enp129s0f0np0']),('nic_coalescing',['ethtool','-c','enp129s0f0np0']),('kernel',['uname','-r'])]:
                r=subprocess.run(command,capture_output=True,text=True,check=True);hardware[label]=r.stdout
            hardware['cache_topology']={str(cpu):[{n:(p/n).read_text().strip() for n in ('level','type','size','shared_cpu_list','coherency_line_size')}
                for p in sorted((Path(f'/sys/devices/system/cpu/cpu{cpu}/cache')).glob('index*'))] for cpu in range(24,32)}
            save(self.base/'hardware.json',hardware)
        self.verify();self.state.update(status='running',worker_pid=os.getpid(),error=None);self.update()

    def verify(self):
        for path,expected in self.manifest['input_sha256'].items():
            if sha(path)!=expected:raise RuntimeError('frozen tuning input changed: '+path)

    def update(self):
        self.state['updated_utc']=now();save(self.base/'status.json',self.state)
        screens=rank(self.state['runs'],self.profiles);table(self.base/'screening.csv',screens)
        rows=[]
        for key,case in self.state['confirmations'].items():
            if not case['complete']:continue
            records=[next(r for r in self.state['runs'] if r['relative']==p) for p in case['selected']]
            points=[r['point'] for r in records];profile,size=key.split('/')
            row=dict(profile=profile,frame_size=int(size),repetitions=3,requested_offered_pps=case['rate_pps'],
                low_loss_all_runs=all(acceptable(p) for p in points),all_zero_loss=all(p['zero_loss'] for p in points),
                all_ordered=all(p['ordering_preserved'] for p in points))
            for metric,stats in summarize(points).items():row.update({metric+'_'+k:v for k,v in stats.items()})
            rows.append(row)
        table(self.base/'confirmed-results.csv',rows)
        screen_count=sum(r['phase']=='screen' for r in self.state['runs'])
        final_count=sum(r['phase'].startswith('confirm') for r in self.state['runs'])
        (ROOT/'bench/NATIVE_SIZE_TUNING_PROGRESS.md').write_text(
            '# Native manager size tuning\n\n'+f'Updated UTC: {self.state["updated_utc"]}. Status: **{self.state["status"]}**.\n\n'+
            f'- Screening runs: **{screen_count}/16**.\n- Audited long-run attempts: **{final_count}**.\n'+
            f'- Complete three-run cases: **{len(rows)}**.\n- Two native NFs, one AF_XDP queue; original core/IRQ placement.\n'+
            '- Default manager executable and prior paper release preserved. No kernel or package changes.\n'+
            f'\nCurrent: `{self.state.get("current")}`.\n\nResults: `{self.base}`.\n\nLast error: `{self.state.get("error")}`.\n')

    def point(self,profile,size,rate,phase,rep,duration):
        if STOP:raise InterruptedError('Stop requested; active point cleanup completed.')
        rate=min(int(1e11/((size+20)*8)),max(1000,int(rate)))
        relative=f'{phase}/{profile}/frame-{size}/rate-{rate}/run-{rep:02d}'
        previous=next((r for r in self.state['runs'] if r['relative']==relative),None)
        if previous:
            if sha(self.base/relative/previous['result_file'])!=previous['sha256']:raise RuntimeError('saved point changed')
            return previous
        self.verify();out=self.base/relative
        if out.exists():raise RuntimeError('unregistered attempt needs audit before resume: '+relative)
        out.parent.mkdir(parents=True,exist_ok=True);self.state['current']=relative;self.update()
        print(now(),'START',relative,flush=True)
        env={**os.environ,'BENCH_CAPACITY_MODE':'1','BENCH_NATIVE_NFS':'2','BENCH_CONFIG':str(self.base/'native.env'),
             'BENCH_NATIVE_MANAGER':self.profiles[profile]['binary']}
        with out.with_suffix('.log').open('w') as log:
            rc=subprocess.run([sys.executable,str(ROOT/'bench/paper/run_point.py'),'--variant',VARIANT,
                '--frame-size',str(size),'--offered-pps',str(rate),'--duration',str(duration),
                '--repetition',str(rep),'--load-label','size-tuning-'+phase,'--output',str(out)],
                env=env,stdout=log,stderr=subprocess.STDOUT).returncode
        verify_restoration(out,VARIANT);self.verify()
        result=out/('point.json' if rc==0 else 'measurement-summary.json');p=json.loads(result.read_text());kind=classify(p)
        if kind in ('sustainable','dut_loss') and not p['ordering_preserved']:kind='ordering_observation'
        if kind=='invalid' or (rc and kind!='generator_censored') or p.get('nf_count')!=2:
            raise RuntimeError(f'invalid tuning point: {relative}: {p.get("errors")}')
        parameters=self.profiles[profile]['parameters'];values={}
        for line in (out/'raw/manager.log').read_text().splitlines():
            if '=' in line:
                key,value=line.split('=',1)
                if value.isdigit():values[key]=int(value)
        fields=dict(frames='frame_count',frame='frame_size',rx='rx_ring_size',tx='tx_ring_size',fill='fill_ring_size',cq='completion_ring_size',nf='nf_ring_size',batch='rx_batch_size')
        if any(values.get(field)!=parameters[key] for key,field in fields.items()) or values.get('nf_ring_burst')!=parameters['batch'] or values.get('tx_batch_size')!=parameters['batch']:
            raise RuntimeError('runtime build settings differ from candidate profile: '+relative)
        record=dict(relative=relative,profile=profile,frame_size=size,rate_pps=rate,phase=phase,repetition=rep,
                    duration=duration,classification=kind,result_file=result.name,sha256=sha(result),point=p)
        self.state['runs'].append(record);self.update()
        print(now(),kind,relative,'rx_mpps',round(p['rx_mpps'],5),'loss_pct',round(p['loss_pct'],6),flush=True)
        if STOP:raise InterruptedError('Stop requested; active point cleanup completed.')
        return record

    def screen(self):
        names=list(self.profiles)
        for rep in (1,2):
            for size in (64,1024):
                order=names.copy();random.Random(20261202+size+rep).shuffle(order)
                for name in order:self.point(name,size,8000000,'screen',rep,8)
        ranked=rank(self.state['runs'],self.profiles)
        if len(ranked)!=len(self.profiles):raise RuntimeError('all profiles must pass source/collector screening')
        top=ranked[0]['profile'];baseline=next(r for r in ranked if r['profile']=='baseline')
        improvement=ranked[0]['score_mpps']/baseline['score_mpps']-1
        winner=top if improvement>=.03 else 'baseline'
        self.state.update(status='screened',current=None,winner=winner,screen_gain_pct=improvement*100)
        self.update();print('SCREEN WINNER',winner,'geometric forwarding change %',round(improvement*100,3),flush=True)

    def confirm(self,winner):
        if winner not in self.profiles:raise ValueError('unknown finalist')
        names=['baseline'] if winner=='baseline' else ['baseline',winner]
        ranked=rank(self.state['runs'],self.profiles)
        for size in SIZES:
            qualified={}
            for name in names:
                key=f'{name}/{size}'
                if self.state['confirmations'].get(key,{}).get('complete'):continue
                row=next(r for r in ranked if r['profile']==name)
                anchor=min(row['rx_mpps_64'],row['rx_mpps_1024'])*1e6
                rate=min(int(anchor*.9),int(1e11/((size+20)*8)));best=None;high=None
                for rep in range(1,5):
                    rec=self.point(name,size,rate,'rate-probe',rep,8);p=rec['point']
                    if rec['classification']=='generator_censored':
                        high=rate;rate=int(min(rate,p['offered_mpps']*1e6)*.8)
                    elif acceptable(p):
                        best=max(best or 0,rate)
                        if high is None:rate=int(rate*1.15)
                        else:rate=(rate+high)//2
                    else:
                        high=rate
                        rate=int(rate*.8) if best is None else (best+rate)//2
                    rate=min(rate,int(1e11/((size+20)*8)))
                if best is None:raise RuntimeError('No low-loss probe rate established: '+key)
                qualified[name]=max(1000,int(best*.98))
            chosen={name:[] for name in qualified}
            retry=set()
            for group in (0,1):
                for rep in (1,2,3):
                    order=list(qualified)
                    if rep%2==0:order.reverse()
                    for name in order:
                        if group==1 and name not in retry:continue
                        if group==1 and rep==1:chosen[name]=[]
                        phase='confirm' if group==0 else 'confirm-backoff'
                        rec=self.point(name,size,qualified[name],phase,rep,30);chosen[name].append(rec)
                failed=[n for n,records in chosen.items() if len(records)!=3 or not all(acceptable(r['point']) for r in records)]
                if not failed:break
                if group==0:
                    retry=set(failed)
                    for name in failed:qualified[name]=max(1000,int(qualified[name]*.85))
            for name,records in chosen.items():
                self.state['confirmations'][f'{name}/{size}']=dict(complete=len(records)==3 and all(r['classification'] in VALID for r in records),
                    low_loss_confirmed=len(records)==3 and all(acceptable(r['point']) for r in records),
                    rate_pps=qualified[name],selected=[r['relative'] for r in records])
            self.update()
        self.state.update(status='complete',current=None,winner=winner);self.update()

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--phase',choices=['screen','confirm'],required=True);parser.add_argument('--winner')
    args=parser.parse_args()
    if os.geteuid()!=0:parser.error('hardware measurements require root')
    base=args.output.resolve()
    if (ROOT/'bench/results').resolve() not in base.parents:parser.error('output must be under bench/results')
    os.sched_setaffinity(0,{0});signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
    worker=Campaign(base)
    with (ROOT/'bench/results/.paper-hardware.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        try:
            worker.prepare()
            if args.phase=='screen':worker.screen()
            else:worker.confirm(args.winner or worker.state['winner'])
        except BaseException as error:
            worker.state.update(status='stopped' if STOP else 'incomplete',error=str(error),current=None);worker.update();raise

if __name__=='__main__':main()
