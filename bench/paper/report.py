#!/usr/bin/env python3
"""Export audited campaign tables; incomplete five-run groups stay unpublished."""
import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import statistics
import sys
import time

ROOT=Path(__file__).resolve().parents[2]
METRICS=('offered_mpps','rx_mpps','rx_wire_gbps','loss_pct',
         'latency_p50_us','latency_p95_us','latency_p99_us','latency_p999_us',
         'cycles_per_packet','cache_misses_per_packet',
         'context_switches_per_million_packets','active_core_equivalents',
         'aggregate_cpu_utilization_pct','dut_budget_utilization_pct')


def atomic_text(path,text):
    pending=path.with_name(path.name+'.pending')
    pending.write_text(text)
    pending.replace(path)


def percentile(values,fraction):
    values=sorted(values)
    position=(len(values)-1)*fraction
    left,right=math.floor(position),math.ceil(position)
    return values[left]+(values[right]-values[left])*(position-left)


def group_rows(points,cases):
    groups={}
    for record,point in points:
        if not record['final'] or record['classification'] not in ('sustainable','dut_loss'): continue
        phase=record['phase']
        case=cases.get(f"{record['variant']}/{record['frame_size']}",{})
        if phase in ('throughput-confirmation','zero-loss-confirmation'):
            selected=case.get('sustainable_offered_pps' if phase=='throughput-confirmation'
                              else 'zero_loss_offered_pps')
            if record['rate_pps']!=selected: continue
        key=(phase,record['variant'],record['frame_size'],record['rate_pps'])
        groups.setdefault(key,[]).append((record,point))
    rows=[]
    for (phase,variant,size,rate),entries in sorted(groups.items()):
        repetitions=[r['repetition'] for r,p in entries]
        if sorted(repetitions)!=[1,2,3,4,5]: continue
        if any(p.get('correctness_pass') is not True or p.get('generator_rate_pass') is not True
               or p.get('cleanup_verified') is not True or p.get('errors')
               or not math.isfinite(p.get('duration_seconds',0))
               or abs(p.get('duration_seconds',0)-30)>.05 for r,p in entries):
            raise ValueError(f'invalid final group: {phase}/{variant}/{size}')
        lossless=all(p['zero_loss'] for r,p in entries)
        sustainable=all(r['classification']=='sustainable' for r,p in entries)
        for metric in METRICS:
            values=[p.get(metric) for r,p in entries]
            zero_rx_undefined=any(v is None for v in values) and all(
                v is not None or p.get('received_packets')==0 for v,(r,p) in zip(values,entries))
            denominator_metric=metric.startswith('latency_') or metric in (
                'cycles_per_packet','cache_misses_per_packet','context_switches_per_million_packets')
            if any(v is not None and (not isinstance(v,(int,float)) or not math.isfinite(v)) for v in values):
                raise ValueError(f'missing/nonfinite final metric: {variant}/{size}/{metric}')
            unavailable=zero_rx_undefined and denominator_metric
            if any(v is None for v in values) and not unavailable:
                raise ValueError(f'missing final metric: {variant}/{size}/{metric}')
            rows.append(dict(phase=phase,variant=variant,frame_size=size,offered_pps=rate,
                repetitions=5,metric=metric,median=None if unavailable else statistics.median(values),
                q1=None if unavailable else percentile(values,.25),q3=None if unavailable else percentile(values,.75),
                minimum=None if unavailable else min(values),maximum=None if unavailable else max(values),
                metric_status='undefined in one or more zero-receive runs' if unavailable else 'measured in all five runs',
                all_runs_zero_loss=lossless,all_runs_sustainable=sustainable,
                latency_distribution='delivered packets; loss present' if not lossless else 'zero measured loss',
                capacity_ceiling_censored=case.get('capacity_ceiling_censored',''),
                capacity_claim=case.get('capacity_claim','')))
    # A sustainable confirmation with zero loss serves both rate definitions.
    for key,case in sorted(cases.items()):
        variant,size=key.split('/')
        if case.get('sustainable_offered_pps')!=case.get('zero_loss_offered_pps'): continue
        selected=[row for row in rows if row['phase']=='throughput-confirmation' and
                  row['variant']==variant and row['frame_size']==int(size)]
        rows.extend({**row,'phase':'zero-loss-confirmation'} for row in selected
                    if row['all_runs_zero_loss'])
    return rows


def csv_text(rows,fields):
    stream=io.StringIO(newline='')
    writer=csv.DictWriter(stream,fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue()


def figures(output,rows):
    sys.path.insert(0,str(ROOT/'bench/analysis'))
    from plot_all import Figure,render_figure,LABELS,METRIC_LABELS
    LABELS['xdp_tx']='XDP_TX (redirect substitute)'
    METRIC_LABELS['rx_wire_gbps']='Wire throughput (Gb/s)'
    specs=(
        ('throughput-confirmation','b1-throughput.svg','XDP_TX vs instrumented DPDK L2fwd',
         ('xdp_tx','dpdk_l2fwd'),('rx_wire_gbps',),6),
        ('throughput-confirmation','b2-throughput.svg','Native manager vs stock-kernel FLASH',
         ('combined_manager_native_only','flash_vanilla'),('rx_wire_gbps',),6),
        ('throughput-confirmation','b3-throughput.svg','ONVM compatibility vs pristine OpenNetVM (supported sizes)',
         ('combined_manager_onvm_only','upstream_open_netvm'),('rx_wire_gbps',),5),
        ('throughput-confirmation','kni-throughput.svg','KNI / kernel / physical recirculation / native AF_XDP',
         ('kni_physical_recirculation',),('rx_wire_gbps',),6),
        ('common-load','b2-common-load.svg','Native manager vs FLASH at the same offered packet rate',
         ('combined_manager_native_only','flash_vanilla'),
         ('latency_p50_us','latency_p99_us','cycles_per_packet','cache_misses_per_packet'),6),
        ('common-load','b3-common-load.svg','ONVM compatibility vs OpenNetVM at the same offered packet rate',
         ('combined_manager_onvm_only','upstream_open_netvm'),
         ('latency_p50_us','latency_p99_us','cycles_per_packet','cache_misses_per_packet'),5),
    )
    generated=[]
    for phase,name,title,variants,metrics,required in specs:
        subset=[r for r in rows if r['phase']==phase and r['variant'] in variants]
        common=set.intersection(*[{r['frame_size'] for r in subset if r['variant']==v} for v in variants])
        if len(common)!=required: continue
        subset=[r for r in subset if r['frame_size'] in common]
        if any(r['median'] is None for r in subset if r['metric'] in metrics): continue
        svg=render_figure(Figure(name,title,variants,metrics),subset)
        atomic_text(output/name,svg)
        generated.append(name)
    return generated


def export(campaign,output):
    state=json.loads((campaign/'campaign-status.json').read_text())
    points=[]
    raw=[]
    for record in state['points']:
        if not record['final']: continue
        path=campaign/record['relative']/'point.json'
        if hashlib.sha256(path.read_bytes()).hexdigest()!=record['sha256']:
            raise ValueError(f'changed final point: {path}')
        point=json.loads(path.read_text())
        points.append((record,point))
        raw.append(dict(phase=record['phase'],variant=record['variant'],
                        frame_size=record['frame_size'],offered_pps=record['rate_pps'],
                        repetition=record['repetition'],classification=record['classification'],
                        zero_loss=point['zero_loss'],directory=str(path.parent),
                        **{m:point.get(m) for m in METRICS}))
    rows=group_rows(points,state['cases'])
    raw_fields=('phase','variant','frame_size','offered_pps','repetition',
                'classification','zero_loss','directory',*METRICS)
    summary_fields=('phase','variant','frame_size','offered_pps','repetitions','metric',
                    'median','q1','q3','minimum','maximum','metric_status','all_runs_zero_loss','all_runs_sustainable',
                    'latency_distribution','capacity_ceiling_censored','capacity_claim')
    atomic_text(output/'audited-final-points.csv',csv_text(raw,raw_fields))
    atomic_text(output/'five-run-summary.csv',csv_text(rows,summary_fields))
    generated=figures(output,rows)
    groups={(r['phase'],r['variant'],r['frame_size'],r['offered_pps']) for r in rows}
    summary=dict(source_status=state['status'],source_updated_utc=state['updated_utc'],
                 audited_final_points=len(raw),complete_five_run_groups=len(groups),
                 acquisition_complete=state['status']=='acquisition_complete',
                 unsupported=state['unsupported'],figures=generated,
                 statistical_definition='median/IQR/min/max across five per-run metrics; latency quantiles are not pooled',
                 throughput_definition='demonstrated sustainable or zero-loss rate; generator-censored upper ranges are not DUT maxima',
                 excluded='direct cross-runtime IPC',
                 completed_variants=state.get('completed_variants',[]),
                 protocol_amendment=state.get('protocol_amendment'),
                 cases=state.get('cases',{}),
                 paired_common_load_points=sum(r['phase']=='common-load' for r,p in points),
                 last_error=state.get('last_error'))
    atomic_text(output/'report-status.json',json.dumps(summary,indent=2,sort_keys=True)+'\n')
    print(json.dumps({k:summary[k] for k in ('source_status','audited_final_points','complete_five_run_groups')}),flush=True)
    return state['status']


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--campaign',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--watch',action='store_true')
    args=parser.parse_args()
    campaign,output=args.campaign.resolve(),args.output.resolve()
    if (ROOT/'bench/results').resolve() not in output.parents:
        parser.error('report output must be under repository benchmark results')
    output.mkdir(parents=True,exist_ok=True)
    while True:
        if not (campaign/'campaign-status.json').exists():
            if not args.watch: parser.error('campaign has not initialized')
            time.sleep(30)
            continue
        status=export(campaign,output)
        if not args.watch or status in ('acquisition_complete','stopped_on_error'): break
        time.sleep(30)
    return 0 if status!='stopped_on_error' else 1


if __name__=='__main__':
    raise SystemExit(main())
