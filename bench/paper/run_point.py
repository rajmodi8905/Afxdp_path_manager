#!/usr/bin/env python3
"""Transactional architecture-specific point runner for the non-IPC campaign."""
import argparse
import json
import math
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"bench/common"))
from metadata import parse_env
import dpu_mac_learning

RUNNERS = {
    "xdp_tx":"baselines/xdp_tx/run.sh",
    "dpdk_l2fwd":"baselines/dpdk_l2fwd/run.sh",
    "combined_manager_native_only":"manager/native_only/run.sh",
    "flash_vanilla":"baselines/flash_vanilla/run_1nf.sh",
    "combined_manager_onvm_only":"manager/onvm_only/run.sh",
    "upstream_open_netvm":"baselines/open_netvm/run.sh",
    "kni_physical_recirculation":"baselines/kni_nic/run.sh",
}
EXTRA_RUNNERS = {"zero_copy_ipc_o2a": "manager/combined/run.sh",
                 "upstream_onvm_af_xdp": "baselines/onvm_af_xdp/run.sh"}


def point_runners(environment):
    runners = {**RUNNERS, **EXTRA_RUNNERS}
    if environment.get('BENCH_MATCHED_BASELINES') == '1':
        runners['upstream_open_netvm'] = 'baselines/onvm_af_xdp/run.sh'
    return runners


def verify_restoration(output, variant):
    state=output/"raw/state"
    subprocess.run([str(ROOT/"bench/common/xdp.sh"),"assert-clean",str(state)],check=True)
    for filename in ("cpu-governors.tsv","hugepages.tsv"):
        for line in (state/filename).read_text().splitlines():
            path,expected=line.split("\t")
            if Path(path).read_text().strip()!=expected:
                raise RuntimeError(f"host restoration mismatch: {path}")
    for line in (state/"nic-channels.tsv").read_text().splitlines():
        iface,expected=line.split("\t")
        result=subprocess.run(["ethtool","-l",iface],check=True,text=True,capture_output=True)
        current=result.stdout.split("Current hardware settings:")[-1]
        observed=[line.split(":",1)[1].strip() for line in current.splitlines() if line.startswith("Combined:")]
        if observed != [expected]:
            raise RuntimeError(f"NIC channel restoration failed: {iface}")
    if variant=="kni_physical_recirculation":
        if Path("/sys/module/rte_kni").exists() or Path("/sys/class/net/amma_kni0").exists():
            raise RuntimeError("KNI cleanup incomplete")
    capacity_state=state/'capacity-steering.json'
    if capacity_state.exists() and json.loads(capacity_state.read_text()).get('restored') is not True:
        raise RuntimeError('capacity steering/IRQ restoration incomplete')
    if capacity_state.exists():
        sys.path.insert(0,str(ROOT/'bench/capacity'))
        from capacity_support import pause_parameters
        for interface,expected in json.loads(capacity_state.read_text()).get('flow_control',{}).items():
            result=subprocess.run(['ethtool','-a',interface],check=True,text=True,capture_output=True)
            if pause_parameters(result.stdout)!=expected:
                raise RuntimeError(f'flow-control restoration mismatch after full cleanup: {interface}')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    runners=point_runners(os.environ)
    parser.add_argument("--variant",choices=runners,default=os.environ.get("BENCH_PAPER_VARIANT"))
    parser.add_argument("--frame-size",type=int,required=True)
    rate=parser.add_mutually_exclusive_group(required=True)
    rate.add_argument("--load-percent",type=float)
    rate.add_argument("--offered-pps",type=float)
    parser.add_argument("--duration",type=int,default=30)
    parser.add_argument("--repetition",type=int,required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--load-label")
    args=parser.parse_args()
    if os.geteuid()!=0: parser.error("point runner requires root")
    if args.variant not in runners: parser.error("set --variant or BENCH_PAPER_VARIANT")
    if not 64<=args.frame_size<=1518 or not 1<=args.duration<=300 or args.repetition<1:
        parser.error("invalid point settings")
    output=args.output.resolve()
    if (ROOT/"bench/results").resolve() not in output.parents:
        parser.error("output must be under repository benchmark results")
    output.mkdir(parents=True,exist_ok=True)
    if (output/"metadata.json").exists():
        parser.error("refusing to overwrite an attempted hardware point")
    line_pps=100000000000/((args.frame_size+20)*8)
    if args.load_percent is not None:
        if not 0<args.load_percent<=100: parser.error("load must be within (0,100]")
        target=math.floor(line_pps*args.load_percent/100)
        load=args.load_percent
    else:
        if not 0<args.offered_pps<=line_pps: parser.error("invalid offered rate")
        target=min(math.floor(line_pps),round(args.offered_pps))
        load=target/line_pps*100
    if target<1: parser.error("target rate rounds to zero")
    config_path=Path(os.environ.get("BENCH_CONFIG",ROOT/"bench/config/amma.env"))
    config=parse_env(config_path)
    environment=os.environ.copy()
    if args.variant in ('upstream_open_netvm', 'upstream_onvm_af_xdp'):
        environment['BENCH_ONVM_PORT_MODE'] = 'af_xdp' if args.variant == 'upstream_onvm_af_xdp' else 'mlx5'
    if args.variant=='zero_copy_ipc_o2a':environment['BENCH_ZERO_COPY_O2A']='1'
    environment.update(BENCH_POINT_MODE="1",BENCH_RUNTIME_EXTRA="150" if environment.get('BENCH_CAPACITY_MODE')=='1' else "45",
        BENCH_REQUESTED_LOAD_PERCENT=str(load),BENCH_PAPER_REPETITION=str(args.repetition))
    if environment.get('BENCH_CAPACITY_MODE')=='1':
        environment['BENCH_CAPACITY_QUEUES']=config['BENCH_QUEUE_COUNT']
    command=["taskset","-c",config["DUT_BENCH_CPUS"],"bash",
        str(ROOT/"bench"/runners[args.variant]),"--output",str(output),
        "--duration",str(args.duration),"--frame-size",str(args.frame_size),
        "--rate-pps",str(target),"--count",str(target*args.duration)]
    if environment.get('BENCH_CAPACITY_MODE')=='1' and environment.get('BENCH_DPU_MAC_LEARNING','1')=='1':
        # Before the DUT starts: refresh BlueField OVS MAC learning (see dpu_mac_learning).
        (output/"raw").mkdir(exist_ok=True)
        dpu_mac_learning.announce(config,output/"raw/dpu-mac-learning.json")
    result=subprocess.run(command,env=environment)
    if result.returncode:
        return result.returncode
    verify_restoration(output,args.variant)
    summary=json.loads((output/"measurement-summary.json").read_text())
    summary.update(repetition=args.repetition,requested_load_percent=load,
                   cleanup_verified=True,load_label=args.load_label)
    temporary=output/"point.json.pending"
    temporary.write_text(json.dumps(summary,indent=2,sort_keys=True)+"\n")
    temporary.replace(output/"point.json")
    print(f"audited hardware point: {output}")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
