#!/usr/bin/env python3
"""Build isolated native manager size candidates; never replace the default binary."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess

ROOT=Path(__file__).resolve().parents[2]
BUILD=ROOT/'bench/.build/native-size-tuning-v2-20261202'
PROFILES={
    'baseline':dict(frames=65536,frame=4096,rx=8192,tx=8192,fill=8192,cq=8192,nf=16384,batch=256),
    'frame2k':dict(frames=65536,frame=2048,rx=8192,tx=8192,fill=8192,cq=8192,nf=16384,batch=256),
    'balanced128':dict(frames=32768,frame=2048,rx=4096,tx=4096,fill=8192,cq=8192,nf=4096,batch=128),
    'headroom512':dict(frames=65536,frame=2048,rx=8192,tx=8192,fill=16384,cq=16384,nf=8192,batch=512),
}
MACROS=dict(frames='AFXDP_NUM_FRAMES',frame='AFXDP_FRAME_SIZE',rx='AFXDP_RX_RING_SIZE',
            tx='AFXDP_TX_RING_SIZE',fill='AFXDP_FILL_RING_SIZE',cq='AFXDP_COMP_RING_SIZE',
            nf='AFXDP_NF_RING_SIZE')

def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def flags(p):
    for key,value in p.items():
        if value<=0 or value&(value-1):raise ValueError(f'{key} must be a power of two')
    if p['frame'] not in (2048,4096) or p['frames']<p['fill'] or p['batch']>min(p['rx'],p['tx'],p['nf']):
        raise ValueError('incompatible frame, ring or batch limits')
    values=[f'-D{macro}={p[key]}' for key,macro in MACROS.items()]
    values += [f'-D{name}={p["batch"]}' for name in ('AFXDP_RX_BATCH_SIZE','AFXDP_TX_BATCH_SIZE','AFXDP_NF_RING_BURST')]
    values.append(f'-DAFXDP_PKT_HOLDER_POOL_SIZE={p["frames"]*2}')
    return values

def main():
    if os.geteuid()==0:raise SystemExit('Build as the repository user, not root.')
    BUILD.mkdir(parents=True,exist_ok=True);manifest={}
    default=ROOT/'onvm/onvm_mgr/build/onvm_mgr_combined';before=sha(default)
    pkg=shlex.split(subprocess.check_output(['pkg-config','--cflags','libxdp','libbpf'],text=True))
    for name,p in PROFILES.items():
        out=BUILD/name;out.mkdir(exist_ok=True);defines=flags(p)
        helper=out/'helper-test'
        with (out/'helper-test.log').open('w') as log:
            subprocess.run(['gcc','-std=gnu11','-Wall','-Wextra','-Werror',*pkg,*defines,
                '-I'+str(ROOT/'onvm/onvm_mgr/afxdp'),str(ROOT/'tests/test_afxdp_helpers.c'),'-o',str(helper)],check=True,stdout=log,stderr=subprocess.STDOUT)
            subprocess.run([str(helper)],check=True,stdout=log,stderr=subprocess.STDOUT)
        command=['make','-C',str(ROOT/'onvm/onvm_mgr'),'-j2','MODE=COMBINED',
            'RTE_SDK='+str(ROOT/'dpdk'),'RTE_TARGET=x86_64-native-linuxapp-gcc',
            'CONFIG_RTE_LIBRTE_MLX5_PMD=n','O='+str(out/'build'),'EXTRA_CFLAGS='+' '.join(defines)]
        with (out/'build.log').open('w') as log:subprocess.run(command,check=True,stdout=log,stderr=subprocess.STDOUT)
        binary=out/'build/onvm_mgr_combined'
        manifest[name]=dict(parameters=p,binary=str(binary),binary_sha256=sha(binary),command=command,
                            umem_payload_bytes=p['frames']*p['frame'],helper_tests_passed=True)
        (BUILD/'profiles.json').write_text(json.dumps(manifest,indent=2)+'\n')
        print(name,'built; UMEM MiB',p['frames']*p['frame']/1024**2,flush=True)
    if sha(default)!=before:raise RuntimeError('default manager binary changed')
    print('All isolated profiles built; default binary unchanged.',flush=True)

if __name__=='__main__':main()
