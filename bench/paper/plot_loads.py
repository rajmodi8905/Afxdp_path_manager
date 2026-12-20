#!/usr/bin/env python3
"""Render load-specific paper figures from complete audited five-run tables."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'bench/analysis'))
from plot_all import Figure,render_figure,METRIC_LABELS

VARIANTS={
    'combined_manager_native_only':'Native AF_XDP manager',
    'flash_vanilla':'Stock-kernel FLASH',
    'combined_manager_onvm_only':'Manager ONVM compatibility',
    'upstream_open_netvm':'Pristine OpenNetVM',
    'kni_physical_recirculation':'KNI / kernel / physical recirculation / native AF_XDP',
}
PHASES={'low-load':'1000 pps','latency-50':'50% of confirmed sustainable rate',
        'latency-90':'90% of confirmed sustainable rate','latency-99':'99% of confirmed sustainable rate'}
PANELS={'latency':('latency_p50_us','latency_p95_us','latency_p99_us','latency_p999_us','loss_pct'),
        'efficiency':('cycles_per_packet','cache_misses_per_packet',
                      'context_switches_per_million_packets','active_core_equivalents')}
METRIC_LABELS.update(latency_p95_us='Latency p95 (us)',latency_p999_us='Latency p99.9 (us)',
                     loss_pct='Packet loss (%)',active_core_equivalents='Active DUT cores')


def atomic_text(path,value):
    temporary=path.with_name(path.name+'.pending')
    temporary.write_text(value)
    temporary.replace(path)


def render_available(rows,output):
    generated=[]
    pending=[]
    for variant,label in VARIANTS.items():
        sizes={64,128,256,512,1024,1518}
        if variant=='combined_manager_onvm_only': sizes.remove(1518)
        for phase,load in PHASES.items():
            for kind,metrics in PANELS.items():
                name=f'{variant}-{phase}-{kind}.svg'
                subset=[r for r in rows if r['variant']==variant and r['phase']==phase and r['metric'] in metrics]
                found={(int(r['frame_size']),r['metric']) for r in subset if r.get('median') not in ('',None)}
                required={(s,m) for s in sizes for m in metrics}
                if not required<=found:
                    pending.append(dict(file=name,missing_or_undefined=len(required-found)))
                    continue
                if any(int(r['repetitions'])!=5 for r in subset):
                    raise ValueError(f'figure requires five repetitions: {name}')
                svg=render_figure(Figure(name,f'{label}: {load}',(variant,),metrics),subset)
                if kind=='latency':
                    # Keep the metric's scope visible in the exported artifact.
                    svg=svg.replace('Point: median;',
                        'Latency: generator TX-burst timestamp to final RX-burst observation; delivered packets. Point: median;')
                atomic_text(output/name,svg)
                generated.append(name)
    status=dict(generated=generated,pending=pending,
                plot_source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                renderer_sha256=hashlib.sha256((ROOT/'bench/analysis/plot_all.py').read_bytes()).hexdigest(),
                unsupported='ONVM compatibility at 1518 bytes: existing 1024-byte copy bound',
                latency_scope='software end-to-end generator return path; delivered-packet quantiles, with loss shown',
                efficiency_scope='fixed DUT CPU budget including IRQ/NAPI and KNI kernel work')
    atomic_text(output/'load-figure-status.json',json.dumps(status,indent=2,sort_keys=True)+'\n')
    return len(generated)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--analysis',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--watch',action='store_true')
    args=parser.parse_args()
    analysis,output=args.analysis.resolve(),args.output.resolve()
    if (ROOT/'bench/results').resolve() not in output.parents:
        parser.error('output must be under repository benchmark results')
    output.mkdir(parents=True,exist_ok=True)
    while True:
        status_path=analysis/'report-status.json'
        summary_path=analysis/'five-run-summary.csv'
        if status_path.exists() and summary_path.exists():
            status=json.loads(status_path.read_text())
            with summary_path.open() as stream: rows=list(csv.DictReader(stream))
            count=render_available(rows,output)
            print(f'Complete load-specific figures: {count}/40',flush=True)
            if not args.watch or status['source_status'] in ('acquisition_complete','stopped_on_error'):
                return 0
        elif not args.watch:
            parser.error('audited five-run summary has not been created')
        time.sleep(30)


if __name__=='__main__':
    raise SystemExit(main())
