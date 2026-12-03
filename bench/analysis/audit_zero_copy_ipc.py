#!/usr/bin/env python3
"""Inventory saved zero-copy IPC evidence against the paper protocol; no hardware access."""
import argparse
import csv
import datetime as dt
import hashlib
import json
from pathlib import Path
import statistics
import subprocess

ROOT=Path(__file__).resolve().parents[2]

def git(root,*args):
    return subprocess.run(['git','-C',str(root),*args],check=True,text=True,capture_output=True).stdout.strip()

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--implementation',type=Path,default=Path('/home/raj.modi/zc_bench'))
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();impl=args.implementation.resolve();out=args.output.resolve()
    if (ROOT/'bench/results').resolve() not in out.parents or out.exists():parser.error('use a fresh result directory')
    evidence={};onvm=[];ipc=[];kni=[]
    def read(path):
        evidence[str(path)]=sha(path);return path.read_text()
    def load(path):return json.loads(read(path))
    for path in sorted((impl/'bench/results/zc-ab').glob('zc-*/point.json')):
        p=load(path);m=load(path.parent/'metadata.json');g=load(path.parent/'generator/result.json')
        resource=load(path.parent/'raw/capacity-resource-plan.json')
        load(path.parent/'raw/paper-thread-affinity.json')
        state=load(path.parent/'raw/state/capacity-steering.json')
        log=read(path.parent/'raw/manager.log')
        failures=[]
        checks=dict(correctness=p['correctness_pass'],source=p['generator_rate_pass'],
            recorded_cleanup=p.get('cleanup_verified') is True,errors_absent=not p['errors'],
            duration=p['duration_seconds']==30,warmup=m['warmup_seconds']==5,
            queues=p['dut_queues']==1 and p['generator_queues']==11,flows=p['traffic_flows']==56,
            pause=p['ethernet_pause_disabled'] and p['pause_control_frames']==0,
            steering_restore=state['restored'],
            expected_workload=p['variant']=='combined_manager_onvm_only' and p['nf_count']==2,
            generator_identity=p['generator']=='multi-queue-sequenced-capacitygen',
            zero_copy_pool='pinned mbufs' in log and 'zero-copy active: yes' in log)
        for key,value in checks.items():
            if not value:failures.append(key)
        for key in ('duplicates','malformed_packets','wrong_path_id','wrong_hop_count','wrong_mac',
                    'bad_timestamps','generator_rx_missed','generator_rx_nombuf','generator_rx_errors',
                    'generator_tx_errors','tx_allocation_failures','sample_overflow'):
            if g[key]:failures.append(key)
        onvm.append(dict(directory=str(path.parent),frame_size=p['frame_size'],duration_seconds=p['duration_seconds'],
            source_commit=m['git']['sha'],variant=p['variant'],nf_count=p['nf_count'],
            offered_mpps=p['offered_mpps'],forwarded_mpps=p['rx_mpps'],loss_pct=p['loss_pct'],
            out_of_order_packets=p['out_of_order_packets'],recorded_protocol_failures=failures,
            executable_hashes=m['running_dut_executables'],dut_cpus=resource['dut_cpus'],
            generator_cpus=resource['generator_cpus'],
            eligibility='ONVM-only measurement; does not exercise cross-chain IPC or match four-hop KNI'))
    for directory in sorted((impl/'logs/stage-9').glob('ipc*')):
        if not directory.is_dir():continue
        data=directory/'capacity-results.csv'
        if not data.exists():continue
        rows=list(csv.DictReader(read(data).splitlines()))
        config=dict(line.split('=',1) for line in read(directory/'crosschain-config.env').splitlines() if '=' in line)
        text=read(directory/'manager.stdout')
        records=[]
        for line in text.splitlines():
            try:r=json.loads(line)
            except json.JSONDecodeError:continue
            if isinstance(r,dict) and r.get('crosschain_ready'):records.append(r)
        for row in rows:
            # This infers hops from configured simple_forward/bridge chains, not from packet validation.
            native=int(row['native_nf_count']);onvm_nfs=int(row['onvm_nf_count'])
            a2o_hops=int(config['a2o_after_native'])+1+onvm_nfs-int(config['a2o_target_service'])+1
            o2a_hops=int(config['o2a_after_service'])+native-int(config['o2a_target_native'])
            ipc.append(dict(directory=str(directory),frame_size=int(row['wire_size']),duration_seconds=int(row['duration_s']),
                configuration=config,inferred_a2o_nf_hops=a2o_hops,inferred_o2a_nf_hops=o2a_hops,
                generator='Linux kernel pktgen; four threads per link in ipcAB series, one in ipclow diagnostic',
                sequenced_final_collector=False,latency_samples_available=False,
                observed_mechanisms=sorted({r.get('handoff_mechanism') for r in records}),
                maximum_copy_packets=max((r.get('handoff_copy_packets',0) for r in records),default=None),
                benchmark_handoff_packets=max((r.get('benchmark_handoff_packets',0) for r in records),default=None),
                eligibility='diagnostic IPC stress evidence; not a final-methodology KNI comparison'))
    old=ROOT/'bench/results/capacity-nopause-20261201';campaign=load(old/'campaign-status.json')
    for size in (64,128,512,1024):
        for relative in campaign['cases'][f'kni_physical_recirculation/{size}']['repetitions']:
            directory=old/relative;p=load(directory/'point.json');m=load(directory/'metadata.json')
            assert p['correctness_pass'] and p['generator_rate_pass'] and p['cleanup_verified'] and not p['errors']
            assert p['duration_seconds']==30 and p['dut_queues']==1 and p['generator_queues']==11
            assert p['traffic_flows']==56 and p['pause_control_frames']==0
            kni.append(dict(directory=str(directory),frame_size=size,offered_mpps=p['offered_mpps'],
                nf_hops=4,nf_hops_evidence='KNI baseline wire-path validation and campaign workload definition',
                generator=p['generator'],duration_seconds=30,
                eligibility='valid historical four-hop KNI+kernel+physical-recirculation measurement; no matching new IPC point'))
    groups=[]
    for size in (64,128,512,1024):
        rs=[r for r in onvm if r['frame_size']==size]
        if rs:
            groups.append(dict(frame_size=size,repetitions=len(rs),variant='zero-copy ONVM-only, IPC disabled',
                offered_mpps=statistics.median(r['offered_mpps'] for r in rs),
                forwarded_mpps=statistics.median(r['forwarded_mpps'] for r in rs),
                minimum_mpps=min(r['forwarded_mpps'] for r in rs),maximum_mpps=max(r['forwarded_mpps'] for r in rs),
                all_recorded_protocol_checks_pass=all(not r['recorded_protocol_failures'] for r in rs)))
    audit=dict(audited_utc=dt.datetime.now(dt.timezone.utc).isoformat(),scope='zero-copy implementation only; copy-based measurements excluded',
        current_workspace=dict(path=str(ROOT),branch=git(ROOT,'branch','--show-current'),commit=git(ROOT,'rev-parse','HEAD')),
        zero_copy_implementation=dict(path=str(impl),commit=git(impl,'rev-parse','HEAD'),
            branch=git(impl,'branch','--show-current'),status=git(impl,'status','--short')),
        onvm_only_runs=onvm,onvm_only_summary=groups,ipc_diagnostic_runs=ipc,historical_kni_runs=kni,
        paper_comparison=dict(status='not ready',completed_matched_pairs=0,required_matched_pairs=12,
            completed_zero_copy_ipc_final_runs=0,required_zero_copy_ipc_final_runs=12,
            historical_kni_final_runs=len(kni),required_new_paired_total_runs=24),evidence_sha256=evidence,
        audit_script_sha256=sha(Path(__file__)))
    out.mkdir(parents=True);(out/'audit.json').write_text(json.dumps(audit,indent=2,sort_keys=True)+'\n')
    with (out/'onvm-only-context.csv').open('w') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(groups[0]));writer.writeheader();writer.writerows(groups)
    print(json.dumps(dict(onvm_only_runs=len(onvm),ipc_diagnostic_runs=len(ipc),historical_kni_runs=len(kni),
        onvm_recorded_check_failures=sum(bool(r['recorded_protocol_failures']) for r in onvm),
        matched_final_pairs=0,evidence_files=len(evidence),audit=str(out/'audit.json')),indent=2))

if __name__=='__main__':main()
