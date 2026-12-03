#!/usr/bin/env python3
"""Verify a compact result snapshot without hardware access or raw packet files."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import statistics

VARIANTS=('combined_manager_native_only','combined_manager_onvm_only','zero_copy_ipc_o2a','kni_physical_recirculation')
SIZES=(64,128,512,1024)
VALID=('sustainable','dut_loss','ordering_observation')

def verify(base):
    manifest=json.loads((base/'snapshot-manifest.json').read_text())
    assert manifest['selected_final_runs']==48
    for name,digest in manifest['sha256'].items():
        path=Path(name)
        assert not path.is_absolute() and '..' not in path.parts,name
        assert hashlib.sha256((base/path).read_bytes()).hexdigest()==digest,name
    state=json.loads((base/'campaign-status.json').read_text())
    assert state['status']=='complete' and state['completed_final_runs']==48
    rows=list(csv.DictReader((base/'final-results.csv').open()))
    indexed={(r['variant'],int(r['frame_size'])):r for r in rows}
    assert len(rows)==len(indexed)==16
    counts=0
    for variant in VARIANTS:
        for size in SIZES:
            case=state['cases'][f'{variant}/{size}'];runs=case['selected']
            assert case['complete'] and len(runs)==3 and {r['repetition'] for r in runs}=={1,2,3}
            points=[]
            for run in runs:
                directory=base/run['relative'];path=directory/'point.json'
                assert hashlib.sha256(path.read_bytes()).hexdigest()==run['result_sha256']
                p=json.loads(path.read_text());assert p==run['result']
                assert run['classification'] in VALID and p['duration_seconds']==30
                assert all(p[k] is True for k in ('correctness_pass','generator_rate_pass','cleanup_verified'))
                assert not p['errors'] and p['nf_count']==(2 if variant in VARIANTS[:2] else 4)
                assert p['dut_queues']==1 and p['pause_control_frames']==0
                audit=json.loads((directory/'raw/zero-copy-audit.json').read_text())
                assert audit['passed'] and not audit['errors']
                metadata=json.loads((directory/'metadata-summary.json').read_text())['fields']
                assert metadata['warmup_seconds']==5 and metadata['implementation_git_sha']==manifest['implementation_commit']
                source=json.loads((directory/'generator/result.json').read_text())
                assert source['target_offered_pps']==case['rate_pps']
                points.append(p);counts+=1
            row=indexed[variant,size]
            assert int(row['requested_offered_pps'])==case['rate_pps']
            for field in row:
                if field.endswith('_median'):
                    key=field.removesuffix('_median');values=[p[key] for p in points]
                    if all(v is not None for v in values):
                        assert float(row[field])==statistics.median(values),(variant,size,field)
                        assert float(row[key+'_minimum'])==min(values)
                        assert float(row[key+'_maximum'])==max(values)
                    else:assert row[field]==''
    paired=list(csv.DictReader((base/'ipc-vs-kni.csv').open()));assert len(paired)==4
    for r in paired:
        size=int(r['frame_size']);a=indexed['zero_copy_ipc_o2a',size];b=indexed['kni_physical_recirculation',size]
        assert a['requested_offered_pps']==b['requested_offered_pps']==r['requested_offered_pps']
        for prefix,source in (('ipc',a),('kni',b)):
            for name,metric in (('actual_offered_mpps','offered_mpps'),('forwarded_mpps','rx_mpps'),('loss_pct','loss_pct')):
                assert float(r[prefix+'_'+name])==float(source[metric+'_median'])
        assert float(r['forwarding_ratio'])==float(a['rx_mpps_median'])/float(b['rx_mpps_median'])
    assert counts==48
    return dict(snapshot_files_verified=len(manifest['sha256']),final_runs=counts,size_cases=16,matched_pairs=12,
        scope='snapshot hashes and saved-result consistency; full raw-identity and host audit are recorded in verification.json')

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('directory',type=Path)
    args=parser.parse_args();print(json.dumps(verify(args.directory.resolve()),indent=2))

if __name__=='__main__':main()
