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
EXTRA_RUNNERS = {"testpmd_io": "baselines/hardware_reference/run.sh",
                 "testpmd_macswap": "baselines/hardware_reference/run.sh",
                 "xdpsock_l2fwd": "baselines/hardware_reference/run.sh",
                 "modern_afxdp_io": "baselines/hardware_reference/run.sh",
                 "modern_afxdp_macswap": "baselines/hardware_reference/run.sh",
                 "modern_afxdp_loop": "baselines/hardware_reference/run.sh",
                 "zero_copy_ipc_o2a": "manager/combined/run.sh",
                 "upstream_onvm_af_xdp": "baselines/onvm_af_xdp/run.sh",
                 # Experiment P4: stock ONVM + in-process XPM native-function adapter.
                 "onvm_native_adapter": "baselines/onvm_native_adapter/run.sh",
                 "onvm_native_adapter_fused": "baselines/onvm_native_adapter/run.sh",
                 "e5_adapter_dedicated": "baselines/onvm_native_adapter/run.sh",
                 "e5_adapter_fused": "baselines/onvm_native_adapter/run.sh",
                 # Mixed-chain and deployment workloads.
                 "zero_copy_ipc_a2o": "manager/combined/run.sh",
                 "independent_concurrent": "manager/combined/run.sh",
                 "e5_throughput_o2a": "manager/combined/run.sh"}
ADAPTER_MODES = {"onvm_native_adapter": "dedicated", "onvm_native_adapter_fused": "fused",
                 "e5_adapter_dedicated": "dedicated", "e5_adapter_fused": "fused"}
# Generator port(s) whose MAC the flow MACs derive from (its receive port);
# every other variant keeps the historical GEN_AF_XDP base.
FLOW_MAC_BASES = {"modern_afxdp_io": ("GEN_AF_XDP",), "modern_afxdp_macswap": ("GEN_AF_XDP",),
                  "testpmd_io": ("GEN_AF_XDP",), "testpmd_macswap": ("GEN_DPDK",),"zero_copy_ipc_a2o": ("GEN_DPDK",),
                  "independent_concurrent": ("GEN_AF_XDP", "GEN_DPDK")}
# Launcher selection variables of the combined runner, per P5 variant.
COMBINED_SELECTORS = {
    "zero_copy_ipc_o2a": {"BENCH_ZERO_COPY_O2A": "1"},
    "zero_copy_ipc_a2o": {"BENCH_ZERO_COPY_A2O": "1"},
    "independent_concurrent": {"BENCH_INDEPENDENT_CHAINS": "1"},
    "e5_throughput_o2a": {"BENCH_ZERO_COPY_O2A": "1", "BENCH_E5_REAL_NFS": "1",
                          "BENCH_E5_THROUGHPUT": "1"},
}


# Bottleneck-model tests (paper Sec. 4), all opt-in. Each CLI option sets the
# environment variable the launcher/capacity code reads; setting the variable
# directly has the same effect. Nothing is recorded unless one is active.
MODEL_OPTIONS = {
    'nf_spin_ns': 'BENCH_NF_SPIN_NS',              # T1: W ns per packet ...
    'nf_spin_index': 'BENCH_NF_SPIN_INDEX',        # ... in this native NF (0-based)
    'dut_af_xdp_irq_cpu': 'BENCH_DUT_AF_XDP_IRQ_CPU',  # T2: Port 0 queue IRQ
    'dut_dpdk_irq_cpu': 'BENCH_DUT_DPDK_IRQ_CPU',      # T2: Port 1 queue IRQ
}
SPIN_VARIANTS = ('combined_manager_native_only', 'zero_copy_ipc_o2a', 'onvm_native_adapter',
                 'onvm_native_adapter_fused')
MANAGER_VARIANTS = ('combined_manager_native_only', 'combined_manager_onvm_only', 'zero_copy_ipc_o2a',
                    'zero_copy_ipc_a2o', 'independent_concurrent', 'e5_throughput_o2a')
PROFILE_MARKER = b'AFXDP_PROFILE_DEMAND=1'
INGRESS_MARKER = b'AFXDP_PROFILE_INGRESS=1'


def model_perturbation(environment, variant):
    """Validated T1/T2 settings in effect for this point, or None."""
    settings = {}
    for name, key in MODEL_OPTIONS.items():
        value = environment.get(key, '')
        if value == '':
            continue
        if not value.isdigit():
            raise ValueError(f'{key} must be a non-negative integer')
        settings[name] = int(value)
    if not settings:
        return None
    if ('nf_spin_ns' in settings) != ('nf_spin_index' in settings):
        raise ValueError('BENCH_NF_SPIN_NS and BENCH_NF_SPIN_INDEX go together')
    if 'nf_spin_ns' in settings:
        if variant not in SPIN_VARIANTS:
            raise ValueError(f'the NF spin needs native NFs: {", ".join(SPIN_VARIANTS)}')
        if settings['nf_spin_ns'] > 1000000:
            raise ValueError('BENCH_NF_SPIN_NS is limited to 1000000 ns')
        # Launcher defaults: one native NF for native-only, two for O2A.
        default = '1' if variant == 'combined_manager_native_only' else '2'
        native_nfs = int(environment.get('BENCH_NATIVE_NFS') or default)
        if native_nfs < 2 or not settings['nf_spin_index'] < native_nfs:
            raise ValueError('BENCH_NF_SPIN_INDEX must name a threaded native NF '
                             '(BENCH_NATIVE_NFS >= 2)')
    if any(name.endswith('_irq_cpu') for name in settings) and environment.get('BENCH_CAPACITY_MODE') != '1':
        raise ValueError('per-role IRQ placement is applied by capacity mode only (BENCH_CAPACITY_MODE=1)')
    settings['environment'] = {MODEL_OPTIONS[name]: str(value) for name, value in settings.items()
                               if name in MODEL_OPTIONS}
    return settings


def manager_binary_profiled(environment, variant, marker=PROFILE_MARKER):
    """True if the manager binary to be launched carries the given profile
    marker (default: demand counters; INGRESS_MARKER: ingress profile)."""
    if variant not in MANAGER_VARIANTS:
        return False
    binary = Path(environment.get('BENCH_MANAGER_BINARY',
                                  ROOT / 'onvm/onvm_mgr/build/onvm_mgr_combined'))
    try:
        return marker in binary.read_bytes()
    except OSError:
        return False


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
    model=parser.add_argument_group("bottleneck-model tests (opt-in)")
    model.add_argument("--nf-spin-ns",type=int,help="T1: busy-wait W ns per packet in one native NF")
    model.add_argument("--nf-spin-index",type=int,help="T1: 0-based native chain position of that NF")
    model.add_argument("--dut-af-xdp-irq-cpu",type=int,help="T2: CPU for the DUT_AF_XDP (Port 0) queue IRQ")
    model.add_argument("--dut-dpdk-irq-cpu",type=int,help="T2: CPU for the DUT_DPDK (Port 1) queue IRQ")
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
    for name,key in MODEL_OPTIONS.items():
        if getattr(args,name) is not None:
            if getattr(args,name)<0: parser.error(f"--{name.replace('_','-')} must be non-negative")
            environment[key]=str(getattr(args,name))
    try:
        perturbation=model_perturbation(environment,args.variant)
    except ValueError as error:
        parser.error(str(error))
    if args.variant in ('upstream_open_netvm', 'upstream_onvm_af_xdp'):
        environment['BENCH_ONVM_PORT_MODE'] = 'af_xdp' if args.variant == 'upstream_onvm_af_xdp' else 'mlx5'
    environment.update(COMBINED_SELECTORS.get(args.variant,{}))
    if args.variant in ADAPTER_MODES:
        environment['BENCH_ONVM_ADAPTER_MODE']=ADAPTER_MODES[args.variant]
        environment['BENCH_ONVM_ADAPTER_WORKLOAD']='1' if args.variant.startswith('e5_') else '0'
    environment.update(BENCH_PAPER_VARIANT=args.variant,BENCH_POINT_MODE="1",BENCH_RUNTIME_EXTRA="150" if environment.get('BENCH_CAPACITY_MODE')=='1' else "45",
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
        dpu_mac_learning.announce(config,output/"raw/dpu-mac-learning.json",
                                  base_roles=FLOW_MAC_BASES.get(args.variant,('GEN_AF_XDP',)))
    profiled=manager_binary_profiled(environment,args.variant)
    ingress=manager_binary_profiled(environment,args.variant,INGRESS_MARKER)
    if perturbation is not None or profiled:
        (output/"raw").mkdir(exist_ok=True)
        (output/"raw/model-perturbation.json").write_text(json.dumps(dict(
            perturbation=perturbation,profile_demand_build=profiled,
            profile_ingress_build=ingress),indent=2,sort_keys=True)+"\n")
    result=subprocess.run(command,env=environment)
    if result.returncode:
        return result.returncode
    verify_restoration(output,args.variant)
    summary=json.loads((output/"measurement-summary.json").read_text())
    summary.update(repetition=args.repetition,requested_load_percent=load,
                   cleanup_verified=True,load_label=args.load_label)
    if perturbation is not None:
        summary['model_perturbation']=perturbation
    if profiled:
        summary['profile_demand_build']=True
    if ingress:
        summary['profile_ingress_build']=True
    temporary=output/"point.json.pending"
    temporary.write_text(json.dumps(summary,indent=2,sort_keys=True)+"\n")
    temporary.replace(output/"point.json")
    print(f"audited hardware point: {output}")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
