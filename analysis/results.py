#!/usr/bin/env python3
"""Validate the final scalar evidence and reproduce the project result tables."""
import argparse
import collections
import csv
import hashlib
import io
import json
from pathlib import Path
import statistics

ROOT=Path(__file__).resolve().parents[1]
VARIANTS={
    'xdp_tx':(0,8,8),'dpdk_l2fwd':(0,1,8),
    'combined_manager_native_only':(2,1,8),'combined_manager_onvm_only':(2,1,8),
    'flash_vanilla':(1,1,8),'upstream_open_netvm':(2,1,8),
    'zero_copy_ipc_o2a':(4,1,9),'kni_physical_recirculation':(4,1,9),
}
SIZES=(64,128,512,1024)
METRICS=('offered_mpps','rx_mpps','rx_wire_gbps','loss_pct','latency_p50_us','latency_p95_us','latency_p99_us','latency_p999_us',
         'active_core_equivalents','dut_budget_utilization_pct','cycles_per_packet','cache_misses_per_packet','context_switches_per_million_packets')

def summarize(rows):
    groups=collections.defaultdict(list)
    for row in rows:
        variant=row['variant'];size=int(row['frame_size']);hops,queues,cores=VARIANTS[variant]
        assert size in SIZES and int(row['nf_hops'])==hops
        assert int(row['dut_queues'])==queues and int(row['dut_cpu_budget'])==cores
        assert int(row['generator_queues'])==(10 if cores==9 else 11)
        assert int(row['traffic_flows'])==56 and float(row['duration_seconds'])==30 and float(row['warmup_seconds'])==5
        for key in ('correctness_pass','generator_rate_pass','cleanup_verified','ethernet_pause_disabled'):
            assert row[key]=='true',(variant,size,key)
        assert int(row['pause_control_frames'])==0
        assert (row['ordering_preserved']=='true')==(int(row['out_of_order_packets'])==0)
        assert len(row['source_point_sha256'])==64
        if variant in ('combined_manager_native_only','combined_manager_onvm_only','zero_copy_ipc_o2a','kni_physical_recirculation'):
            assert row['implementation_commit']=='be49d2e4dc75ae4f81c9fae53ecd123c04c1b728'
        offered=float(row['offered_mpps']);received=float(row['rx_mpps']);loss=float(row['loss_pct'])
        assert 0<received<=offered and abs(loss-(offered-received)/offered*100)<1e-7
        assert abs(received*(size+20)*8/1000-float(row['rx_wire_gbps']))<1e-7
        assert abs(offered*1e6/int(row['requested_offered_pps'])-1)<=.01
        groups[variant,size].append(row)
    assert set(groups)=={(v,s) for v in VARIANTS for s in SIZES}
    output=[]
    for (variant,size),runs in sorted(groups.items()):
        assert len(runs)==3 and {int(r['repetition']) for r in runs}=={1,2,3}
        assert len({r['requested_offered_pps'] for r in runs})==1
        hops,queues,cores=VARIANTS[variant]
        result=dict(variant=variant,frame_size=size,nf_hops=hops,dut_queues=queues,dut_cpu_budget=cores,
            generator_queues=runs[0]['generator_queues'],repetitions=3,requested_offered_pps=runs[0]['requested_offered_pps'],
            acquisition=runs[0]['acquisition'],source_limit_observed=any(r['source_limit_observed']=='true' for r in runs),
            all_runs_ordered=all(r['ordering_preserved']=='true' for r in runs),
            all_runs_zero_loss=all(float(r['loss_pct'])==0 for r in runs),
            out_of_order_packets_total=sum(int(r['out_of_order_packets']) for r in runs))
        for metric in METRICS:
            values=[float(r[metric]) for r in runs]
            result.update({metric+'_median':statistics.median(values),metric+'_minimum':min(values),metric+'_maximum':max(values)})
        output.append(result)
    by_case={(r['variant'],r['frame_size']):r for r in output}
    for size in SIZES:
        a=by_case['zero_copy_ipc_o2a',size];b=by_case['kni_physical_recirculation',size]
        assert a['requested_offered_pps']==b['requested_offered_pps']
    return output

def encode(rows):
    stream=io.StringIO();writer=csv.DictWriter(stream,fieldnames=list(rows[0]),lineterminator='\n')
    writer.writeheader();writer.writerows(rows);return stream.getvalue()

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--check',action='store_true')
    args=parser.parse_args();path=ROOT/'results/final_results.csv'
    with (ROOT/'results/runs.csv').open() as stream:runs=list(csv.DictReader(stream))
    output=summarize(runs);text=encode(output)
    source=json.loads((ROOT/'results/provenance.json').read_text())
    assert hashlib.sha256((ROOT/'results/runs.csv').read_bytes()).hexdigest()==source['final_runs_sha256'],'Final per-run evidence changed'
    for name,expected in source['manager_source_sha256'].items():
        assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==expected,'Tested runtime source changed: '+name
    if args.check:assert path.read_text()==text,'Final table differs from per-run evidence; regenerate with python3 analysis/results.py'
    else:path.write_text(text)
    print(f'Verified {len(runs)} final runs, {len(output)} cases, eight variants and 12 matched IPC/KNI pairs.')
    print('Tested runtime C/H source hashes match. Full raw-identity audits are referenced in results/provenance.json.')

if __name__=='__main__':main()
