#!/usr/bin/env python3
"""Audit selected three-run capacity groups and export standalone SVG figures."""
import argparse
import csv
import hashlib
import io
import json
import math
import os
from pathlib import Path
import statistics
import sys
import time

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'bench/analysis'))
from plot_all import Figure,render_figure,LABELS,METRIC_LABELS
SIZES={64,128,512,1024}
VARIANTS=('xdp_tx','dpdk_l2fwd','combined_manager_native_only','flash_vanilla',
          'combined_manager_onvm_only','upstream_open_netvm','kni_physical_recirculation')
METRICS=('offered_mpps','rx_mpps','rx_wire_gbps','loss_pct','latency_p50_us','latency_p95_us',
         'latency_p99_us','latency_p999_us','cycles_per_packet','cache_misses_per_packet',
         'context_switches_per_million_packets','active_core_equivalents','dut_budget_utilization_pct','out_of_order_packets')
LABELS.update(xdp_tx='XDP_TX',combined_manager_native_only='Native AF_XDP',
              combined_manager_onvm_only='ONVM compatibility',upstream_open_netvm='Pristine OpenNetVM',
              kni_physical_recirculation='KNI physical path')
METRIC_LABELS.update(offered_mpps='Offered (Mpps)',rx_mpps='Forwarded (Mpps)',rx_wire_gbps='Wire rate (Gb/s)',
    loss_pct='Packet loss (%)',latency_p95_us='Latency p95 (us)',latency_p999_us='Latency p99.9 (us)',
    active_core_equivalents='Active cores (C0)',dut_budget_utilization_pct='DUT C0 residency (%)')


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def atomic(path,value):
    pending=path.with_name(path.name+'.pending');pending.write_text(value);pending.replace(path)


def csv_string(rows):
    if not rows:return ''
    stream=io.StringIO();writer=csv.DictWriter(stream,fieldnames=list(rows[0]))
    writer.writeheader();writer.writerows(rows);return stream.getvalue()


def audited_rows(base,state):
    records={r['relative']:r for r in state['points']};rows=[];sources={}
    for key,case in state['cases'].items():
        if not case.get('complete'):continue
        variant,size=key.split('/');size=int(size)
        nf_count=state.get('nf_counts',{}).get(variant,dict(xdp_tx=0,dpdk_l2fwd=0,
            combined_manager_native_only=1,flash_vanilla=1,combined_manager_onvm_only=2,
            upstream_open_netvm=2,kni_physical_recirculation=4)[variant])
        censored=[r for r in state['points'] if r.get('variant')==variant and r.get('frame_size')==size
                  and r['classification']=='generator_censored']
        upper_censored=case['generator_upper_range_censored'] or bool(censored)
        selected=[records[relative] for relative in case['repetitions']]
        if (variant not in VARIANTS or size not in SIZES or len(selected)!=3 or
            {r['repetition'] for r in selected}!={1,2,3} or
            {r['rate_pps'] for r in selected}!={case['rate_pps']}):raise ValueError(f'invalid selected group: {key}')
        points=[]
        for record in selected:
            path=base/record['relative']/'point.json'
            actual=sha(path)
            if actual!=record['sha256']:raise ValueError(f'changed final point: {path}')
            p=json.loads(path.read_text())
            if p.get('nf_count',nf_count)!=nf_count or (variant=='combined_manager_native_only' and nf_count==2 and p.get('nf_count')!=2):
                raise ValueError(f'NF workload mismatch: {path}')
            if (record['classification'] not in ('sustainable','dut_loss','ordering_observation') or record['duration_seconds']!=30 or
                not all(p.get(k) is True for k in ('correctness_pass','generator_rate_pass','cleanup_verified','capacity_mode')) or
                p.get('errors') or abs(p['duration_seconds']-30)>.05 or
                (p['variant'],p['frame_size'],p['repetition'])!=(variant,size,record['repetition']) or
                p['traffic_flows']!=56 or p['generator_queues']!=11):raise ValueError(f'invalid final point: {path}')
            points.append(p);sources[str(path)]=actual
        for metric in METRICS:
            values=[p.get(metric) for p in points]
            if any(v is not None and (not isinstance(v,(int,float)) or not math.isfinite(v)) for v in values):
                raise ValueError(f'invalid metric: {key}/{metric}')
            defined=all(v is not None for v in values)
            if not defined and not ((metric.startswith('latency_') or metric.endswith('_per_packet') or metric=='context_switches_per_million_packets')
                                    and all(v is not None or p['received_packets']==0 for v,p in zip(values,points))):
                raise ValueError(f'missing metric: {key}/{metric}')
            values=sorted(values) if defined else None
            rows.append(dict(variant=variant,frame_size=size,nf_count=nf_count,metric=metric,repetitions=3,
                median=statistics.median(values) if defined else None,
                q1=(values[0]+values[1])/2 if defined else None,q3=(values[1]+values[2])/2 if defined else None,
                minimum=values[0] if defined else None,maximum=values[2] if defined else None,
                metric_status='measured' if defined else 'undefined in zero-return run',
                requested_offered_pps=case['rate_pps'],dut_queues=points[0]['dut_queues'],
                actual_offered_mpps_median=statistics.median(p['offered_mpps'] for p in points),
                loss_pct_median=statistics.median(p['loss_pct'] for p in points),
                all_runs_zero_loss=all(p['zero_loss'] for p in points),
                all_runs_ordered=all(p.get('ordering_preserved',True) for p in points),
                all_runs_sustainable=all(p['sustainable'] for p in points),
                generator_upper_range_censored=upper_censored,
                calibration_source_censored=any(r.get('phase')=='calibration' for r in censored),
                long_run_source_censored=any(r.get('phase')=='final' for r in censored)))
    return rows,sources


def figures(output,rows):
    specs=[]
    for variants,label in [(('xdp_tx','dpdk_l2fwd'),'XDP_TX / standalone DPDK'),
        (('combined_manager_native_only','flash_vanilla'),LABELS['combined_manager_native_only']+' / FLASH (1 NF, stock kernel)'),
        (('combined_manager_onvm_only','upstream_open_netvm'),'ONVM compatibility / pristine OpenNetVM'),
        (('kni_physical_recirculation',),'KNI four-hop physical path')]:
        name='-'.join(variants)
        specs.append((name+'-throughput.svg',label,variants,('offered_mpps','rx_mpps','rx_wire_gbps','loss_pct')))
    for variant in VARIANTS:
        specs += [(variant+'-latency.svg',LABELS[variant]+': delivered-packet latency',(variant,),
                   ('offered_mpps','latency_p50_us','latency_p95_us','latency_p99_us','latency_p999_us','loss_pct')),
                  (variant+'-efficiency.svg',LABELS[variant]+': CPU at qualified stress load',(variant,),
                   ('cycles_per_packet','cache_misses_per_packet','active_core_equivalents'))]
    generated=[];pending=[]
    for name,label,variants,metrics in specs:
        subset=[r for r in rows if r['variant'] in variants and r['metric'] in metrics]
        required={(v,s,m) for v in variants for s in SIZES for m in metrics}
        found={(r['variant'],r['frame_size'],r['metric']) for r in subset if r['median'] is not None}
        if required!=found:
            pending.append(dict(file=name,missing_or_undefined=len(required-found)));continue
        rendered=render_figure(Figure(name,label,variants,metrics),subset,min_repetitions=3)
        rendered=rendered.replace('minimum 3 repetitions','3 independent 30s repetitions; qualified source loads; loss retained')
        atomic(output/name,rendered);generated.append(name)
    return generated,pending


def export(base):
    state_bytes=(base/'campaign-status.json').read_bytes()
    state=json.loads(state_bytes);rows,sources=audited_rows(base,state)
    LABELS['combined_manager_native_only']=f"Native AF_XDP ({state.get('nf_counts',{}).get('combined_manager_native_only',1)} NFs)"
    LABELS['flash_vanilla']='FLASH (1 NF)'
    LABELS['combined_manager_onvm_only']='ONVM compatibility (2 NFs)'
    LABELS['upstream_open_netvm']='Pristine OpenNetVM (2 NFs)'
    output=base/'analysis';output.mkdir(exist_ok=True)
    atomic(output/'audited-three-run-summary.csv',csv_string(rows))
    wide={}
    for row in rows:
        key=(row['variant'],row['frame_size'])
        if key not in wide:
            wide[key]={k:row[k] for k in ('variant','frame_size','nf_count','repetitions','dut_queues',
                'requested_offered_pps','actual_offered_mpps_median','loss_pct_median',
                'all_runs_zero_loss','all_runs_ordered','all_runs_sustainable','generator_upper_range_censored',
                'calibration_source_censored','long_run_source_censored')}
        for stat in ('median','q1','q3','minimum','maximum'):
            wide[key][row['metric']+'_'+stat]=row[stat]
    atomic(output/'final-results.csv',csv_string([wide[k] for k in sorted(wide,key=lambda k:(VARIANTS.index(k[0]),k[1]))]))
    generated,pending=figures(output,rows)
    status=dict(source_status=state['status'],complete_variants=state['completed_variants'],
        selected_cases=len(sources)//3,planned_cases=28,selected_final_points=len(sources),planned_final_points=84,
        generated_figures=generated,pending_figures=pending,point_sha256=sources,
        report_sha256=sha(__file__),renderer_sha256=sha(ROOT/'bench/analysis/plot_all.py'),
        acquisition_manifest_sha256=sha(base/'acquisition-manifest.json'),
        campaign_status_sha256=hashlib.sha256(state_bytes).hexdigest(),
        source_censoring_policy='Include both calibration and rejected long-run source/collector limitations; original acquisition summaries are preserved.',
        ordering_amendment_sha256=sha(base/'protocol-amendment-ordering.json') if (base/'protocol-amendment-ordering.json').exists() else None,
        nf_count_amendment_sha256=sha(base/'protocol-amendment-nf-count.json') if (base/'protocol-amendment-nf-count.json').exists() else None,
        nf_counts=state.get('nf_counts',{}),
        scope='Seven implementations, four sizes, three repetitions, no direct IPC',
        interpretation='Observed forwarding at qualified stress load; generator-censored upper ranges do not prove DUT maximum.',
        latency='Delivered-packet whole-path software timing; loss retained; KNI includes external reflector.')
    status['flow_control']=json.loads((base/'acquisition-manifest.json').read_text()).get('flow_control','Historical acquisition: no no-PAUSE guarantee')
    atomic(output/'report-status.json',json.dumps(status,indent=2,sort_keys=True)+'\n')
    return status


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--campaign',type=Path,required=True)
    parser.add_argument('--watch',action='store_true');args=parser.parse_args()
    os.sched_setaffinity(0,{0})
    while True:
        status=export(args.campaign.resolve())
        print(f"Audited {status['selected_final_points']}/84 selected runs; {len(status['generated_figures'])}/18 figures",flush=True)
        if not args.watch or status['source_status'] in ('complete','incomplete','stopped'):break
        time.sleep(30)


if __name__=='__main__':main()
