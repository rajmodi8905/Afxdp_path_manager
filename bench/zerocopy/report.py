#!/usr/bin/env python3
"""Independent consistency audit and paper tables for a completed zero-copy campaign."""
import argparse
import csv
import datetime as dt
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import statistics
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'bench/paper'))
from run_point import verify_restoration
from measure_point import audit_sequence_bitmap
sys.path.insert(0,str(ROOT/'bench/capacity'))
from capacity_support import audit_flows
sys.path.insert(0,str(ROOT/'bench/zerocopy'))
from audit import audit_records

NATIVE='combined_manager_native_only';ONVM='combined_manager_onvm_only';IPC='zero_copy_ipc_o2a';KNI='kni_physical_recirculation'
VARIANTS=(NATIVE,ONVM,IPC,KNI);SIZES=(64,128,512,1024)

def sha(path):
    digest=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):digest.update(block)
    return digest.hexdigest()

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('directory',type=Path)
    args=parser.parse_args();base=args.directory.resolve();os.sched_setaffinity(0,{0})
    state=json.loads((base/'campaign-status.json').read_text());manifest=json.loads((base/'inputs/acquisition-manifest.json').read_text())
    assert state['status']=='complete' and state['completed_final_runs']==48
    for path,digest in manifest['sha256'].items():assert sha(Path(path))==digest,path
    rows=list(csv.DictReader((base/'final-results.csv').open()));assert len(rows)==16
    indexed={(r['variant'],int(r['frame_size'])):r for r in rows};audits=[];run_ids=set()
    for variant in VARIANTS:
        for size in SIZES:
            case=state['cases'][f'{variant}/{size}'];selected=case['selected']
            assert case['complete'] and len(selected)==3 and {r['repetition'] for r in selected}=={1,2,3}
            for run in selected:
                directory=base/run['relative'];p=json.loads((directory/'point.json').read_text())
                assert sha(directory/'point.json')==run['result_sha256'] and p==run['result']
                assert p['correctness_pass'] and p['generator_rate_pass'] and p['cleanup_verified'] and not p['errors']
                assert p['duration_seconds']==30 and p['nf_count']==(2 if variant in (NATIVE,ONVM) else 4)
                assert p['dut_queues']==1 and p['ethernet_pause_disabled'] and p['pause_control_frames']==0
                expected_queues=10 if variant in (IPC,KNI) else 11
                assert p['generator_queues']==expected_queues and p['traffic_flows']==56
                m=json.loads((directory/'metadata.json').read_text())
                assert m['warmup_seconds']==5 and m['implementation_git_sha']==manifest['implementation_commit']
                manager=[e for e in m['running_dut_executables'] if e['path']==str(base/'inputs/onvm_mgr_combined')]
                assert len(manager)==1 and manager[0]['sha256']==manifest['sha256'][str(base/'inputs/onvm_mgr_combined')]
                if variant in (ONVM,IPC):
                    for nf in ('simple_forward','bridge'):
                        path=Path(manifest['implementation_root'])/f'examples/{nf}/build/{nf}'
                        assert any(e['path']==str(path) and e['sha256']==manifest['sha256'][str(path)] for e in m['running_dut_executables'])
                source=json.loads((directory/'generator/result.json').read_text())
                assert source['run_id'] not in run_ids
                run_ids.add(source['run_id'])
                assert source['target_offered_pps']==case['rate_pps']
                samples=sorted(float(line) for line in (directory/'generator/latency-us.txt').read_text().splitlines())
                assert audit_flows(directory/'generator',source,audit_sequence_bitmap,samples)==[]
                records=[]
                for line in (directory/'raw/manager.log').read_text().splitlines():
                    try:r=json.loads(line)
                    except json.JSONDecodeError:continue
                    if isinstance(r,dict):records.append(r)
                errors,evidence=audit_records(records,variant,source['received_packets']+source['warmup_received_packets'])
                assert not errors,(run['relative'],errors)
                steering=json.loads((directory/'raw/state/capacity-steering.json').read_text());assert steering['restored']
                affinity=json.loads((directory/'raw/paper-thread-affinity.json').read_text())
                dut={c for t in affinity['dut'] for c in t['measured']};gen={c for t in affinity['generator'] for c in t['measured']}
                assert not dut&gen
                if variant in (IPC,KNI):
                    assert dut<=set(range(23,32)) and gen<=set(range(1,23))
                    assert all(q['cpu']==23 for port in steering['queue_plan'].values() for q in port.values())
                if variant==IPC:
                    assert source['wrong_hop_count']==0 and source['recirculation_transitions']==0
                else:
                    if variant==KNI:assert source['received_packets']<=source['recirculation_transitions']<=source['offered_packets']
                audits.append(dict(relative=run['relative'],variant=variant,frame_size=size,repetition=run['repetition'],
                    offered_mpps=p['offered_mpps'],rx_mpps=p['rx_mpps'],loss_pct=p['loss_pct'],out_of_order_packets=p['out_of_order_packets'],
                    recorded_restoration=True,independent_flow_identity_reaudit=True,zero_copy_audit=True))
            row=indexed[variant,size]
            for metric in ('offered_mpps','rx_mpps','loss_pct','latency_p50_us','latency_p99_us','active_core_equivalents'):
                values=[r['result'][metric] for r in selected]
                assert float(row[metric+'_median'])==statistics.median(values),(variant,size,metric)
    paired=[]
    for size in SIZES:
        a=indexed[IPC,size];b=indexed[KNI,size]
        assert a['requested_offered_pps']==b['requested_offered_pps']
        paired.append(dict(frame_size=size,requested_offered_pps=a['requested_offered_pps'],
            ipc_actual_offered_mpps=a['offered_mpps_median'],kni_actual_offered_mpps=b['offered_mpps_median'],
            ipc_forwarded_mpps=a['rx_mpps_median'],kni_forwarded_mpps=b['rx_mpps_median'],
            ipc_loss_pct=a['loss_pct_median'],kni_loss_pct=b['loss_pct_median'],
            forwarding_ratio=float(a['rx_mpps_median'])/float(b['rx_mpps_median'])))
    with (base/'ipc-vs-kni.csv').open('w') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(paired[0]),lineterminator='\n');writer.writeheader();writer.writerows(paired)
    previous=ROOT/'bench/results/capacity-nopause-20261201/analysis/final-results.csv'
    old={(r['variant'],int(r['frame_size'])):r for r in csv.DictReader(previous.open())}
    changes=[]
    for variant in (NATIVE,ONVM):
        for size in SIZES:
            a=indexed[variant,size];b=old[variant,size]
            error=abs(float(a['offered_mpps_median'])/float(b['offered_mpps_median'])-1)*100
            changes.append(dict(variant=variant,frame_size=size,new_offered_mpps=a['offered_mpps_median'],previous_offered_mpps=b['offered_mpps_median'],
                offered_difference_pct=error,offered_within_one_percent=error<=1,new_forwarded_mpps=a['rx_mpps_median'],previous_forwarded_mpps=b['rx_mpps_median'],
                new_loss_pct=a['loss_pct_median'],previous_loss_pct=b['loss_pct_median']))
    with (base/'standalone-vs-previous.csv').open('w') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(changes[0]),lineterminator='\n');writer.writeheader();writer.writerows(changes)
    verify_restoration(base/state['runs'][-1]['relative'],state['runs'][-1]['variant'])
    verification=dict(verified_utc=dt.datetime.now(dt.timezone.utc).isoformat(),selected_final_runs=48,completed_cases=16,
        completed_matched_ipc_kni_pairs=12,independent_sequence_bitmap_and_latency_reaudit='pass',frozen_inputs='pass',
        zero_copy_and_four_hop_audits='pass',final_host_restoration='pass',report_script_sha256=sha(Path(__file__)),
        previous_results_sha256=sha(previous),runs=audits)
    (base/'verification.json').write_text(json.dumps(verification,indent=2,sort_keys=True)+'\n')
    names={NATIVE:'Native-only, 2 NFs',ONVM:'ONVM-only, 2 NFs',IPC:'Zero-copy O2A, 4 NF hops',KNI:'KNI + Linux + physical recirculation, 4 logical NF hops'}
    lines=['# New zero-copy manager results — 2 December 2026','',
        '**48/48 final runs complete:** four variants, four frame sizes, three independent 30-second repetitions after five-second warmups. '
        'Every manager invocation uses frozen implementation `be49d2e4dc75ae4f81c9fae53ecd123c04c1b728`.','',
        'Medians across three repetitions. Frames include FCS; wire Gb/s additionally includes 20 bytes of preamble/IFG. '
        'Loss is retained. These are controlled fixed-load stress measurements, not zero-loss maximum-rate certification.','',
        '| Variant | Bytes | Actual offered Mpps | Forwarded Mpps | Observed min–max Mpps | Loss % | p50 µs | p99 µs | Active cores |',
        '|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for variant in VARIANTS:
        for size in SIZES:
            r=indexed[variant,size]
            lines.append(f"| {names[variant]} | {size} | {float(r['offered_mpps_median']):.5f} | {float(r['rx_mpps_median']):.5f} | "
                f"{float(r['rx_mpps_minimum']):.5f}–{float(r['rx_mpps_maximum']):.5f} | {float(r['loss_pct_median']):.5f} | "
                f"{float(r['latency_p50_us_median']):.2f} | {float(r['latency_p99_us_median']):.2f} | {float(r['active_core_equivalents_median']):.3f} |")
    lines += ['', 'Latency describes delivered packets, timestamped before generator TX to final generator RX on the same clock. '
        'It includes NICs/cables/queues and does not describe missing packets. Percentiles are per-run values, then summarized across runs.','',
        'Native-only and ONVM-only each use two NFs, one DUT queue and CPUs24–31; the source retains 11 TX/RX queues and CPUs1–23. '
        'For the paired four-hop IPC/KNI comparison, both use DUT CPUs23–31, generator CPUs1–22, ten TX/RX queues and 56 flows. '
        'Generator EAL initializes on local CPU22, with its displaced TX worker on CPU11; IPC EAL initializes on local CPU24, '
        'and IPC control plus the two active DUT IRQs use CPU23. The packet-processing worker layout is preserved. '
        'The new paired budget is explicitly different from the historical eight-core KNI campaign; KNI is rerun here.','',
        'The IPC route is Port1 → ONVM service1 → service2 → O2A → native NF0 → NF1 → Port0. '
        'KNI executes two inline logical NFs, the existing KNI/Linux path and extra physical recirculation, followed by two native NFs. '
        'It is an architecture-level comparison: NF process placement and the extra KNI traversal differ. '
        'The requested offered rate is equal for IPC and KNI at each size; actual offered rates are retained separately. '
        'A2O and simultaneous bidirectional performance are outside this paired acquisition.','',
        'Zero-copy means no userspace payload copies after UMEM admission for the supported single-segment packet shape. '
        'Measured socket zero-copy mode, zero payload-copy counters, NF/handoff coverage, ownership counters and shutdown conservation '
        'are checked; pointer-identity mechanism proofs remain in the implementation source archive. '
        'Native-only retains its existing ring allocator when the mbuf-backed representation is not needed.','',
        'Validation: the independent audit reconciles raw per-flow bitmaps and latency identities for all 48 selected runs, '
        'rechecks zero-copy gates, confirms common paired rates/disjoint affinities, verifies frozen source/binary hashes and final host restoration. '
        'Ethernet PAUSE is disabled, with zero measured PAUSE deltas. No dependencies were installed and no kernel was patched.','',
        'Packet reordering observations (all retained and explicitly flagged):','']
    reordered=[r for r in audits if r['out_of_order_packets']]
    lines += [f"- `{r['relative']}`: {r['out_of_order_packets']} out-of-order packet(s)." for r in reordered] or ['- None observed.']
    lines += ['', 'Files:','',
        '- `final-results.csv`: all throughput, loss, latency, CPU, cycle/cache and context-switch statistics, with ranges.',
        '- `ipc-vs-kni.csv`: matched offered loads and four-hop architecture comparison.',
        '- `standalone-vs-previous.csv`: rerun native/ONVM results with actual offered-rate differences shown.',
        '- `campaign-status.json`: every attempt and selected independent repetitions; calibration/rejected points are excluded from final counts.',
        '- `verification.json`: independent verification of the 48 selected final runs.',
        '- `inputs/`: protocol, frozen binaries, source archives, source/dependency hashes and preparation notes.',
        '- `final/`: individual `point.json`, generator identity bitmaps/latency samples, NIC/perf/CPU/affinity logs and zero-copy audit.',
        '- `qualification/`, `calibration/`, `preparation/`: supporting and rejected evidence, separately labeled.',
        '- `evidence-sha256.txt`: checksums of every other saved result file.','',f'Absolute directory: `{base}`.','']
    (base/'README.md').write_text('\n'.join(lines))
    files=sorted(p for p in base.rglob('*') if p.is_file() and p.name!='evidence-sha256.txt')
    (base/'evidence-sha256.txt').write_text(''.join(f'{sha(p)}  {p.relative_to(base)}\n' for p in files))
    print(json.dumps(dict(final_runs=48,cases=16,matched_pairs=12,host_restoration='pass',reordered_runs=len(reordered),evidence_files=len(files)),indent=2))

if __name__=='__main__':main()
