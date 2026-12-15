#!/usr/bin/env python3
"""Audit and summarize a completed FLASH one-queue acquisition without retesting."""
import argparse
import csv
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import statistics
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'bench/paper'))
from run_point import verify_restoration

def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):h.update(block)
    return h.hexdigest()

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('directory',type=Path)
    base=parser.parse_args().directory.resolve()
    state=json.loads((base/'status.json').read_text());inputs=json.loads((base/'inputs.json').read_text())
    assert state['status']=='complete' and state['completed_final_runs']==12 and state['completed_sizes']==4
    for name,digest in inputs['input_sha256'].items():assert sha(Path(name))==digest,name
    rows=list(csv.DictReader((base/'comparison.csv').open()));assert len(rows)==4
    reference=ROOT/'bench/results/capacity-nopause-20261201/analysis/final-results.csv'
    previous={(r['variant'],r['frame_size']):r for r in csv.DictReader(reference.open())}
    for row in rows:
        for variant,prefix in (('combined_manager_native_only','previous_native_'),('flash_vanilla','previous_7q_flash_')):
            old=previous[variant,row['frame_size']]
            for metric in ('rx_mpps','offered_mpps','loss_pct'):
                assert float(row[prefix+metric])==float(old[metric+'_median'])
        assert row['requested_offered_pps']==previous['combined_manager_native_only',row['frame_size']]['requested_offered_pps']
    audited=[]
    for run in state['runs']:
        out=base/run['relative'];assert sha(out/run['result_file'])==run['sha256']
        point=json.loads((out/run['result_file']).read_text());assert point==run['point']
        assert point['correctness_pass'] and point['generator_rate_pass'] and not point['errors']
        assert point['nf_count']==1 and point['dut_queues']==1 and point['pause_control_frames']==0
        assert point['duration_seconds']==(30 if run['phase']=='final' else 5)
        source=json.loads((out/'generator/result.json').read_text())
        for key in ('duplicates','malformed_packets','wrong_path_id','wrong_hop_count','wrong_mac',
                    'bad_timestamps','generator_rx_missed','generator_rx_nombuf','generator_rx_errors',
                    'generator_tx_errors','tx_allocation_failures','sample_overflow'):
            assert source[key]==0,(run['relative'],key,source[key])
        assert source['queues']==11 and source['flows']==56
        monitor=(out/'raw/monitor.log').read_text()
        assert re.findall(r'thread_id: (\d+), queue: (\d+)',monitor)==[('0','0')]
        assert 'TOTAL SOCKET IN JSON: 1' in monitor and 'Creating socket #0 for a UMEM with queue #0' in monitor
        kernel=json.loads((out/'raw/kernel-contract.json').read_text())
        assert kernel['stock_kernel'] and kernel['flash_kernel_interface_absent'] and not kernel['flash_kernel_module_loaded']
        resource=json.loads((out/'raw/capacity-resource-plan.json').read_text())
        assert list(resource['irq_plan'].values())[0]['0']['cpu']==31
        affinity=json.loads((out/'raw/paper-thread-affinity.json').read_text())
        assert any(t['measured']==[24] for t in affinity['dut'])
        assert json.loads((out/'raw/state/capacity-steering.json').read_text())['restored']
        audited.append(dict(relative=run['relative'],repetition=run['repetition'],phase=run['phase'],
            frame_size=run['frame_size'],offered_mpps=point['offered_mpps'],rx_mpps=point['rx_mpps'],
            loss_pct=point['loss_pct'],out_of_order_packets=point['out_of_order_packets'],
            correctness_pass=True,generator_rate_pass=True,observed_flash_threads=1,observed_flash_queues=1))
    for row in rows:
        selected=[r for r in state['runs'] if r['phase']=='final' and r['frame_size']==int(row['frame_size'])]
        assert len(selected)==3 and {r['repetition'] for r in selected}=={1,2,3}
        for metric in ('offered_mpps','rx_mpps','loss_pct','rx_wire_gbps'):
            assert float(row[metric+'_median'])==statistics.median(r['point'][metric] for r in selected)
    # The last snapshot describes the host state restored after the campaign.
    verify_restoration(base/state['runs'][-1]['relative'],'flash_vanilla')
    verification=dict(verified_utc=dt.datetime.now(dt.timezone.utc).isoformat(),final_runs=12,qualifications=2,
        final_host_restoration='pass',frozen_input_hashes='pass',runtime_one_nf_one_queue='pass',
        generator_and_packet_integrity='pass',paper_results_kind='forwarding under fixed overload; loss retained',
        all_ordered=all(r['out_of_order_packets']==0 for r in audited),
        report_script_sha256=sha(Path(__file__)),previous_reference_path=str(reference),previous_reference_sha256=sha(reference),runs=audited)
    (base/'verification.json').write_text(json.dumps(verification,indent=2,sort_keys=True)+'\n')
    lines=['# FLASH with one queue — 2026-12-02','',
        'Complete: 12/12 final measurements, four frame sizes, three independent 30-second repetitions each. '
        'Each measurement follows a five-second warmup. Low-rate 64/1024-byte endpoint qualifications also passed.','',
        '| Frame bytes incl. FCS | Offered Mpps | FLASH 1-NF/1-queue Mpps | Min–max Mpps | Loss % | Prior native 2-NF/1-queue Mpps |',
        '|---:|---:|---:|---:|---:|---:|']
    for r in rows:
        lines.append(f"| {r['frame_size']} | {float(r['offered_mpps_median']):.5f} | {float(r['rx_mpps_median']):.5f} | "
            f"{float(r['rx_mpps_minimum']):.5f}–{float(r['rx_mpps_maximum']):.5f} | {float(r['loss_pct_median']):.5f} | "
            f"{float(r['previous_native_rx_mpps']):.5f} |")
    lines.extend(['','Medians across three repetitions; min–max is the observed range, not a confidence interval. '
        'Requested rates match the prior native cases; actual offered rates are reported. '
        'Loss is retained as a DUT outcome. These are fixed-load stress/overload measurements, '
        'not maximum zero-loss capacity or RFC 2544 certification.','',
        'Both use one DUT queue. FLASH still performs one NF hop; the earlier native result performs two. '
        'The NF count and datapath stages therefore remain different. Native and seven-queue FLASH '
        'numbers in comparison.csv are earlier measurements, not rerun here.','',
        'FLASH uses the unchanged existing stock-kernel benchmark binaries and size settings '
        '(8192 RX/TX/fill/completion rings; 4096-byte frames; 65536 reserved frames; batch 256). '
        'Worker CPU 24, queue IRQ CPU 31, monitor CPU 26; DUT CPU budget 24–31. '
        'The configured worker affinity range is 24–31; runtime evidence verifies its one packet worker on CPU 24. '
        'The generator keeps 11 TX/RX queues, 56 sequenced traffic flows and CPUs 1–23. '
        'Ethernet PAUSE is disabled and measured PAUSE frame deltas are zero. '
        'Kernel remains 6.8.0-138-generic; no kernel changes or package installations.','',
        'All measurements passed packet identity, NF-hop, duplicate, malformed-packet, generator/collector '
        'and restoration gates. Packet reordering observations:',''])
    reordered=[r for r in audited if r['phase']=='final' and r['out_of_order_packets']]
    lines.extend([f"- `{r['relative']}`: {r['out_of_order_packets']} packet(s) out of order." for r in reordered] or ['- None observed.'])
    lines.extend(['','Artifacts:','',
        '- `comparison.csv`: three-run statistics, previous native and seven-queue FLASH comparisons.',
        '- `status.json`: every attempt, classifications, selected points and progress.',
        '- `inputs.json`: frozen source, configuration and binary hashes.',
        '- `verification.json`: independent audit and final host-restoration check.',
        '- `final/frame-{size}/run-{rep}-attempt-{attempt}/`: per-run point.json, raw NIC/CPU/perf/runtime logs, '
        'generator accounting, sequence bitmaps and latency samples.',
        '- `qualification/`: low-rate endpoint checks.',
        '- `evidence-sha256.txt`: hashes of every other file in this result directory.','',
        f'Absolute result directory: `{base}`.',
        f'Progress tracker: `{ROOT}/bench/FLASH_ONE_QUEUE_PROGRESS.md`.',''])
    (base/'README.md').write_text('\n'.join(lines))
    files=sorted(p for p in base.rglob('*') if p.is_file() and p.name!='evidence-sha256.txt')
    (base/'evidence-sha256.txt').write_text(''.join(f'{sha(p)}  {p.relative_to(base)}\n' for p in files))
    print(json.dumps(dict(final_runs=12,final_host_restoration='pass',reordered_runs=reordered,evidence_files=len(files)),indent=2))

if __name__=='__main__':main()
