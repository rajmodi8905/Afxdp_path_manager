#!/usr/bin/env python3
"""Repeat native two-NF measurements after auditing the measured FLASH settings."""
import argparse
import csv
import datetime as dt
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'bench/paper'))
from campaign import classify
from run_point import verify_restoration

VARIANT='combined_manager_native_only'
SIZES=(64,128,512,1024)
VALID=('sustainable','dut_loss','ordering_observation')
METRICS=('offered_mpps','rx_mpps','rx_wire_gbps','loss_pct','latency_p50_us',
         'latency_p99_us','active_core_equivalents','cycles_per_packet')

def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def now():return dt.datetime.now(dt.timezone.utc).isoformat()
def save(path,value):
    temporary=path.with_name(path.name+'.pending')
    temporary.write_text(json.dumps(value,indent=2,sort_keys=True)+'\n');temporary.replace(path)

def summarize(values):
    return {k:dict(median=statistics.median(p[k] for p in values),
                   minimum=min(p[k] for p in values),maximum=max(p[k] for p in values)) for k in METRICS}

def export(base,state,old):
    rows=[]
    for size in SIZES:
        points=[r['point'] for r in state['runs'] if r['frame_size']==size and r['classification'] in VALID]
        if len(points)!=3:continue
        summary=summarize(points);native=old['cases'][f'{VARIANT}/{size}'];flash=old['cases'][f'flash_vanilla/{size}']
        row=dict(frame_size=size,native_nfs=2,native_queues=1,repetitions=3,
                 requested_offered_pps=native['rate_pps'],configuration_changed=False,
                 previous_native_rx_mpps=native['summary']['rx_mpps']['median'],
                 previous_native_loss_pct=native['summary']['loss_pct']['median'],
                 previous_flash_rx_mpps=flash['summary']['rx_mpps']['median'],
                 previous_flash_offered_mpps=flash['summary']['offered_mpps']['median'],
                 previous_flash_loss_pct=flash['summary']['loss_pct']['median'],flash_nfs=1,flash_queues=7)
        row['change_from_previous_native_pct']=(summary['rx_mpps']['median']/row['previous_native_rx_mpps']-1)*100
        for metric,stats in summary.items():row.update({metric+'_'+k:v for k,v in stats.items()})
        row['all_ordered']=all(p['ordering_preserved'] for p in points)
        row['all_zero_loss']=all(p['zero_loss'] for p in points)
        rows.append(row)
    if rows:
        stream=io.StringIO();writer=csv.DictWriter(stream,fieldnames=list(rows[0]),lineterminator='\n')
        writer.writeheader();writer.writerows(rows);(base/'comparison.csv').write_text(stream.getvalue())
    complete=sum(r['classification'] in VALID for r in state['runs'])
    state.update(completed_runs=complete,completed_sizes=len(rows),updated_utc=now())
    save(base/'status.json',state)
    tracker=(f'# Native manager: measured FLASH settings verification\n\n'
        f'Updated UTC: {state["updated_utc"]}. Status: **{state["status"]}**.\n\n'
        f'- Valid final runs: **{complete}/12**; complete sizes: **{len(rows)}/4**.\n'
        '- Existing AF_XDP ring/frame/batch values already match the measured FLASH baseline.\n'
        '- No manager configuration or datapath change; this is a repeatability check, not a tuning improvement claim.\n'
        '- Native: two NFs and one queue. Prior FLASH: one NF and seven queues.\n'
        '- Same requested offered rates as the previous native cases; three 30-second runs per size.\n'
        '- Original paper result release is preserved. Kernel unchanged.\n\n'
        f'Current: `{state.get("current")}`.\n\nResults: `{base}`.\n\n'
        f'Last error: `{state.get("error")}`.\n')
    (ROOT/'bench/NATIVE_FLASH_SETTINGS_PROGRESS.md').write_text(tracker)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline',type=Path,default=ROOT/'bench/results/capacity-nopause-20261201')
    parser.add_argument('--output',type=Path,required=True);parser.add_argument('--plan',action='store_true')
    args=parser.parse_args();old=json.loads((args.baseline/'campaign-status.json').read_text())
    plan=[dict(frame_size=s,offered_pps=old['cases'][f'{VARIANT}/{s}']['rate_pps'],repetition=r) for s in SIZES for r in (1,2,3)]
    if args.plan:print(json.dumps(dict(configuration_changed=False,native_nfs=2,plan=plan),indent=2));return
    if os.geteuid()!=0:parser.error('measurement requires approved root access')
    os.sched_setaffinity(0,{0});base=args.output.resolve()
    if (ROOT/'bench/results').resolve() not in base.parents:parser.error('output must be under bench/results')
    if base.exists():parser.error('use a fresh output directory; measurements are never overwritten')
    base.mkdir(parents=True)
    profile=base/'native.env';profile.write_bytes((args.baseline/'preparation/single-queue-limit.env').read_bytes())
    original=json.loads((args.baseline/'acquisition-manifest.json').read_text())
    amendment=json.loads((args.baseline/'protocol-amendment-nf-count.json').read_text())
    hashes={**original['sha256'],**amendment['sha256'],str(Path(__file__).resolve()):sha(__file__),str(profile):sha(profile)}
    def verify():
        for path,expected in hashes.items():
            if sha(path)!=expected:raise RuntimeError('measured input changed: '+path)
    verify()
    audit=dict(created_utc=now(),configuration_changed=False,
        target='Actual measured FLASH baseline, not unmodified upstream default ring sizes',
        matched=dict(rx_ring=8192,tx_ring=8192,fill_ring=8192,completion_ring=8192,
                     frame_bytes=4096,reserved_frames_per_queue=65536,batch_packets=256,
                     bind_mode='zero-copy',wait_mode='busy-wait'),
        differences=dict(native_nfs=2,flash_nfs=1,native_queues=1,flash_queues=7,
            native_nf_ring_entries=16384,flash_nf_ring_entries=None,
            native_initial_fill_frames=8192,flash_initial_fill_frames=4096,
            flash_frame_pool_entries_per_queue=4096,native_frame_pool_entries=65536,
            native_umem='hugetlbfs',flash_umem='ordinary memfd pages'),
        interpretation='Changing an already matched parameter is a no-op. This run checks repeatability; it cannot establish a tuning gain or isolate the cause of differences against FLASH.',
        input_sha256=hashes,baseline=str(args.baseline.resolve()),planned_points=plan)
    save(base/'settings-audit.json',audit)
    state=dict(status='running',started_utc=now(),configuration_changed=False,runs=[],current=None,error=None)
    export(base,state,old)
    with (ROOT/'bench/results/.paper-hardware.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        try:
            for item in plan:
                size,rep,rate=item['frame_size'],item['repetition'],item['offered_pps']
                for attempt in (1,2):
                    verify();relative=f'final/frame-{size}/run-{rep:02d}-attempt-{attempt:02d}'
                    out=base/relative;out.parent.mkdir(parents=True,exist_ok=True)
                    state['current']=relative;export(base,state,old)
                    print(now(),'START',relative,'requested_pps',rate,flush=True)
                    env={**os.environ,'BENCH_CAPACITY_MODE':'1','BENCH_NATIVE_NFS':'2','BENCH_CONFIG':str(profile)}
                    with out.with_suffix('.log').open('w') as stream:
                        rc=subprocess.run([sys.executable,str(ROOT/'bench/paper/run_point.py'),
                            '--variant',VARIANT,'--frame-size',str(size),'--offered-pps',str(rate),
                            '--duration','30','--repetition',str(rep),'--load-label','flash-settings-repeat',
                            '--output',str(out)],env=env,stdout=stream,stderr=subprocess.STDOUT).returncode
                    verify_restoration(out,VARIANT);verify()
                    result=out/('point.json' if rc==0 else 'measurement-summary.json')
                    p=json.loads(result.read_text());kind=classify(p)
                    if kind in ('sustainable','dut_loss') and not p['ordering_preserved']:kind='ordering_observation'
                    if p.get('nf_count')!=2 or kind=='invalid' or (rc and kind!='generator_censored'):
                        raise RuntimeError(f'invalid point: {relative}: {p.get("errors")}')
                    state['runs'].append(dict(relative=relative,frame_size=size,repetition=rep,attempt=attempt,
                        classification=kind,point=p,result_file=result.name,sha256=sha(result)))
                    export(base,state,old)
                    print(now(),kind,relative,'offered_mpps',p['offered_mpps'],'rx_mpps',p['rx_mpps'],'loss_pct',p['loss_pct'],flush=True)
                    if kind in VALID:break
                else:raise RuntimeError('Source/collector did not qualify at the fixed comparison rate: '+relative)
            state.update(status='complete',current=None);export(base,state,old)
        except BaseException as error:
            state.update(status='incomplete',error=str(error));export(base,state,old);raise

if __name__=='__main__':main()
