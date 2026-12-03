#!/usr/bin/env python3
"""Measure stock-kernel one-NF FLASH on one queue at the prior native loads."""
import argparse
import csv
import datetime as dt
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import signal
import statistics
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'bench/paper'))
from campaign import classify
from run_point import verify_restoration

VARIANT='flash_vanilla'
SIZES=(64,128,512,1024)
VALID=('sustainable','dut_loss','ordering_observation')
STOP=False
METRICS=('offered_mpps','rx_mpps','rx_wire_gbps','loss_pct','latency_p50_us','latency_p99_us',
         'active_core_equivalents','cycles_per_packet','cache_misses_per_packet')
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def now():return dt.datetime.now(dt.timezone.utc).isoformat()
def save(path,value):
    temp=path.with_name(path.name+'.pending');temp.write_text(json.dumps(value,indent=2,sort_keys=True)+'\n');temp.replace(path)
def stop(signum,frame):
    global STOP
    STOP=True

def export(base,state,old):
    rows=[];complete=0
    for size in SIZES:
        selected=[r for r in state['runs'] if r['phase']=='final' and r['frame_size']==size and r['classification'] in VALID]
        complete+=len(selected)
        if len(selected)!=3:continue
        if {r['repetition'] for r in selected}!={1,2,3}:raise RuntimeError('duplicate final repetition')
        points=[r['point'] for r in selected];native=old['cases'][f'combined_manager_native_only/{size}'];flash=old['cases'][f'flash_vanilla/{size}']
        row=dict(frame_size=size,repetitions=3,flash_nfs=1,flash_queues=1,native_nfs=2,native_queues=1,
            requested_offered_pps=native['rate_pps'],
            previous_native_rx_mpps=native['summary']['rx_mpps']['median'],
            previous_native_offered_mpps=native['summary']['offered_mpps']['median'],
            previous_native_loss_pct=native['summary']['loss_pct']['median'],
            previous_7q_flash_rx_mpps=flash['summary']['rx_mpps']['median'],
            previous_7q_flash_offered_mpps=flash['summary']['offered_mpps']['median'],
            previous_7q_flash_loss_pct=flash['summary']['loss_pct']['median'])
        for metric in METRICS:
            values=[p[metric] for p in points]
            if all(v is not None for v in values):
                row.update({metric+'_median':statistics.median(values),metric+'_minimum':min(values),metric+'_maximum':max(values)})
            else:row.update({metric+'_median':None,metric+'_minimum':None,metric+'_maximum':None})
        row.update(all_zero_loss=all(p['zero_loss'] for p in points),all_ordered=all(p['ordering_preserved'] for p in points),
                   all_sustainable=all(p['sustainable'] for p in points))
        rows.append(row)
    if rows:
        out=io.StringIO();writer=csv.DictWriter(out,fieldnames=list(rows[0]),lineterminator='\n');writer.writeheader();writer.writerows(rows)
        (base/'comparison.csv').write_text(out.getvalue())
    state.update(completed_final_runs=complete,completed_sizes=len(rows),updated_utc=now());save(base/'status.json',state)
    (ROOT/'bench/FLASH_ONE_QUEUE_PROGRESS.md').write_text(
        '# FLASH one-queue benchmark progress\n\n'+f'Updated UTC: {state["updated_utc"]}. Status: **{state["status"]}**.\n\n'+
        f'- Completed final runs: **{complete}/12**; complete sizes: **{len(rows)}/4**.\n'+
        '- Sizes: 64, 128, 512, 1024 Ethernet bytes including FCS. Three 30-second repetitions and five-second warmups.\n'+
        '- FLASH: one NF and one queue, worker CPU24, IRQ CPU31, DUT budget24–31.\n'+
        '- Same requested offered rates as the prior native two-NF, one-queue paper cases.\n'+
        '- Original FLASH code/binaries, ring/frame/batch settings and seven-queue results preserved.\n'+
        '- No native-manager tests, kernel changes or package installations.\n\n'+
        f'Current: `{state.get("current")}`.\n\nResults: `{base}`.\n\nLast error: `{state.get("error")}`.\n')

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args();base=args.output.resolve()
    if os.geteuid()!=0:parser.error('hardware measurement requires approved root access')
    if (ROOT/'bench/results').resolve() not in base.parents or base.exists():parser.error('use a fresh path under bench/results')
    os.sched_setaffinity(0,{0});signal.signal(signal.SIGINT,stop);signal.signal(signal.SIGTERM,stop)
    oldbase=ROOT/'bench/results/capacity-nopause-20261201';old=json.loads((oldbase/'campaign-status.json').read_text())
    with (ROOT/'bench/results/.paper-hardware.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);base.mkdir(parents=True)
        config=base/'flash-one-queue.env';config.write_bytes((oldbase/'preparation/single-queue-limit.env').read_bytes())
        original=json.loads((oldbase/'acquisition-manifest.json').read_text())
        paths=[Path(p) for p in original['sha256'] if Path(p).is_file()]+[Path(__file__),config]
        hashes={str(p.resolve()):sha(p) for p in paths}
        build=Path((ROOT/'bench/.build/flash_vanilla/current').resolve())
        for p in (build/'monitor/monitor',build/'examples/l2fwd/l2fwd'):
            if sha(p)!=original['sha256'][str(p)]:raise RuntimeError('FLASH binary changed since previous measurement')
        save(base/'inputs.json',dict(created_utc=now(),input_sha256=hashes,variant=VARIANT,nfs=1,dut_queues=1,
            irq_cpu=31,worker_cpu=24,source_cpus='1-23',durations=dict(warmup=5,qualification=5,final=30),
            policy='Match prior native requested offered rates and single-queue IRQ placement. Retain valid DUT loss and ordering observations. Source/collector failures do not count; retry once at the same rate.',
            differences_from_native='FLASH one NF, native two NFs; FLASH inline worker versus native staged routing.'))
        state=dict(status='running',started_utc=now(),worker_pid=os.getpid(),runs=[],current=None,error=None)
        export(base,state,old)
        def verify():
            for path,digest in hashes.items():
                if sha(path)!=digest:raise RuntimeError('frozen input changed: '+path)
        def run(size,rate,phase,rep,attempt,duration):
            if STOP:raise InterruptedError('User requested stopping; previous point cleanup completed.')
            verify();relative=f'{phase}/frame-{size}/run-{rep:02d}-attempt-{attempt:02d}';out=base/relative
            out.parent.mkdir(parents=True,exist_ok=True);state['current']=relative;export(base,state,old)
            print(now(),'START',relative,'requested_pps',rate,flush=True)
            env={**os.environ,'BENCH_CAPACITY_MODE':'1','BENCH_CONFIG':str(config),'BENCH_FLASH_SINGLE_QUEUE_IRQ_CPU':'31'}
            with out.with_suffix('.log').open('w') as log:
                rc=subprocess.run([sys.executable,str(ROOT/'bench/paper/run_point.py'),'--variant',VARIANT,
                    '--frame-size',str(size),'--offered-pps',str(rate),'--duration',str(duration),
                    '--repetition',str(rep),'--load-label','flash-one-queue-'+phase,'--output',str(out)],
                    env=env,stdout=log,stderr=subprocess.STDOUT).returncode
            verify_restoration(out,VARIANT);verify();name='point.json' if rc==0 else 'measurement-summary.json'
            result=out/name;p=json.loads(result.read_text());kind=classify(p)
            if kind in ('sustainable','dut_loss') and not p['ordering_preserved']:kind='ordering_observation'
            if kind=='invalid' or (rc and kind!='generator_censored') or p['nf_count']!=1 or p['dut_queues']!=1:
                raise RuntimeError(f'invalid one-queue point: {relative}: {p.get("errors")}')
            fairness=json.loads((out/'raw/fairness.json').read_text());resource=json.loads((out/'raw/capacity-resource-plan.json').read_text())
            if fairness['queue_count']!=1 or not any(q['cpu']==31 for queues in resource['irq_plan'].values() for q in queues.values()):
                raise RuntimeError('FLASH queue/IRQ profile did not match requested configuration')
            state['runs'].append(dict(relative=relative,phase=phase,frame_size=size,repetition=rep,attempt=attempt,
                classification=kind,point=p,result_file=name,sha256=sha(result)));export(base,state,old)
            print(now(),kind,relative,'offered_mpps',round(p['offered_mpps'],5),'rx_mpps',round(p['rx_mpps'],5),'loss_pct',round(p['loss_pct'],6),flush=True)
            return kind
        try:
            for size in (64,1024):
                if run(size,56000,'qualification',1,1,5) not in VALID:raise RuntimeError('one-queue endpoint qualification failed')
            for size in SIZES:
                for rep in (1,2,3):
                    for attempt in (1,2):
                        if run(size,old['cases'][f'combined_manager_native_only/{size}']['rate_pps'],'final',rep,attempt,30) in VALID:break
                    else:raise RuntimeError(f'Generator/collector cannot qualify at the fixed native offered rate: {size} bytes')
            state.update(status='complete',current=None);export(base,state,old)
        except BaseException as error:
            state.update(status='stopped' if STOP else 'incomplete',current=None,error=str(error));export(base,state,old);raise

if __name__=='__main__':main()
