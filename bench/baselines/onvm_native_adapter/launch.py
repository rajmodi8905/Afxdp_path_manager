#!/usr/bin/env python3
"""Transactional launcher: stock OpenNetVM over two AF_XDP PMD ports with the
P4 native-function adapter (BENCH_ONVM_ADAPTER_MODE=dedicated|fused).

Same transaction as bench/baselines/onvm_af_xdp/launch.py (host snapshot,
owned XDP marks, registered PIDs, measure_point.py, cleanup), with the XPM
O2A topology: ingress DUT_DPDK (ONVM port 0, net_af_xdp0), egress DUT_AF_XDP
(ONVM port 1, net_af_xdp1), 2 ONVM stages then 2 native stages, 4 hops.
BENCH_ONVM_ADAPTER_WORKLOAD=1 runs the scan, encrypt and monitor chain instead.
Use through bench/paper/run_point.py with the onvm_native_adapter[_fused]
or e5_adapter_dedicated|fused variant. Requires root and point mode.
"""

import argparse
import os
from pathlib import Path
import re
import resource
import signal
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / 'bench/common'))
from metadata import parse_env
sys.path.insert(0, str(ROOT / 'bench/review'))
from adapter_plan import plan, MODES, WORKLOAD_SECOND, WORKLOAD_SIGNATURE
sys.path.insert(0, str(ROOT / 'bench/baselines/onvm_af_xdp'))
import pmd_build
sys.path.insert(0, str(HERE))
import build_record

L2FWD = ROOT / 'bench/baselines/open_netvm/build/amma_onvm_l2fwd'


def wait_text(process, path, predicate, description, seconds=30):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(description + ' exited before readiness; inspect ' + str(path))
        if path.exists() and predicate(path.read_text(errors='replace')):
            return
        time.sleep(.05)
    raise RuntimeError(description + ' readiness timeout; inspect ' + str(path))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--duration', type=int, required=True)
    parser.add_argument('--frame-size', type=int, required=True)
    parser.add_argument('--rate-pps', type=int, required=True)
    parser.add_argument('--count', type=int, required=True)
    args = parser.parse_args()
    if os.geteuid() != 0 or os.environ.get('BENCH_POINT_MODE') != '1':
        parser.error('root and the sequenced point runner are required')
    output = args.output.resolve()
    if (ROOT / 'bench/results').resolve() not in output.parents:
        parser.error('output must be under benchmark results')
    if not 1 <= args.duration <= 300 or not 64 <= args.frame_size <= 1518 or args.rate_pps <= 0 \
            or args.count != args.rate_pps * args.duration:
        parser.error('invalid point parameters')
    mode = os.environ.get('BENCH_ONVM_ADAPTER_MODE', '')
    if mode not in MODES:
        parser.error('BENCH_ONVM_ADAPTER_MODE must be dedicated or fused')
    if os.environ.get('BENCH_NATIVE_NFS', '2') != '2' or os.environ.get('BENCH_ONVM_NFS', '2') != '2':
        parser.error('the P4 comparison is the 2 ONVM + 2 native O2A chain')
    workload = os.environ.get('BENCH_ONVM_ADAPTER_WORKLOAD', '0')
    if workload not in ('0', '1'):
        parser.error('BENCH_ONVM_ADAPTER_WORKLOAD must be 0 or 1')
    signature = os.environ.get('BENCH_E5_SIGNATURE', WORKLOAD_SIGNATURE)
    if not re.fullmatch(r'[!-~]{1,23}', signature):
        parser.error('invalid BENCH_E5_SIGNATURE')
    second = os.environ.get('BENCH_E5_SECOND_NF', 'aes_encrypt')
    if second not in WORKLOAD_SECOND:
        parser.error('BENCH_E5_SECOND_NF must be aes_encrypt or nf_router')
    placement = plan(mode, workload == '1', signature, second)
    variant = placement['variant']
    config = parse_env(Path(os.environ['BENCH_CONFIG']))
    if config['DUT_BENCH_CPUS'] != placement['dut_cpus'] or config['GEN_BENCH_CPUS'] != placement['generator_cpus']:
        parser.error('use the crossing-profile CPU budgets (DUT 23-31, generator 1-22)')
    if config['BENCH_QUEUE_COUNT'] != '1':
        parser.error('one queue per port is required')
    build = Path(os.environ.get('ONVM_AFXDP_BUILD_ROOT', ROOT / 'bench/.build/onvm_af_xdp'))
    upstream = build / 'upstream'
    manager = upstream / 'onvm/onvm_mgr/build/onvm_mgr'
    if not all(path.is_file() for path in (manager, L2FWD, build / 'build-manifest.json')):
        parser.error('run the AF_XDP PMD baseline setup first')
    for directory in (upstream, upstream / 'dpdk'):
        if subprocess.check_output(['git', '-C', str(directory), 'status', '--porcelain'], text=True).strip():
            parser.error('upstream baseline checkout is dirty')
    try:
        _, selected, pmd_evidence = pmd_build.select(build, os.environ, 'af_xdp')
        adapter_evidence = build_record.verify(build)
    except (pmd_build.BuildError, RuntimeError) as error:
        parser.error(str(error))
    if pmd_evidence is not None:
        manager = selected
    forwarding = Path((pmd_evidence or {}).get('forwarding_nf', L2FWD))
    binaries = {'amma_onvm_l2fwd': forwarding, 'onvm_native_adapter_nf': Path(adapter_evidence['nf']),
                **{name: Path(entry['path']) for name, entry in adapter_evidence['upstream_nfs'].items()}}
    os.sched_setaffinity(0, {0})
    resource.setrlimit(resource.RLIMIT_MEMLOCK, (resource.RLIM_INFINITY, resource.RLIM_INFINITY))
    common = ROOT / 'bench/common'
    state = output / 'raw/state'
    state.mkdir(parents=True, exist_ok=True)
    (output / 'raw/nf').mkdir(exist_ok=True)
    if pmd_evidence is not None:
        pmd_build.record(output, pmd_evidence)
    (output / 'raw/adapter-build.json').write_text(__import__('json').dumps(
        dict(adapter_evidence, placement=placement), indent=2, sort_keys=True) + '\n')
    completed = False
    # Same added-work setting as XPM's native NF threads (bench/manager/combined/run.sh).
    inherited = {name: value for name, value in os.environ.items() if not name.startswith('AFXDP_NF_SPIN_')}
    if os.environ.get('BENCH_NF_SPIN_NS'):
        inherited.update(AFXDP_NF_SPIN_NS=os.environ['BENCH_NF_SPIN_NS'],
                         AFXDP_NF_SPIN_INDEX=os.environ['BENCH_NF_SPIN_INDEX'])
    environment = dict(inherited, BENCH_DURATION_SECONDS=str(args.duration),
                       BENCH_CHAIN_LENGTH='4', BENCHMARK='onvm-native-adapter', VARIANT=variant)
    processes = []

    def command(arguments, **kwargs):
        return subprocess.run(list(map(str, arguments)), env=environment, check=True, **kwargs)

    def spawn(arguments, path, label, cwd=None):
        with path.open('w') as log:
            process = subprocess.Popen(list(map(str, arguments)), env=environment, stdout=log,
                                       stderr=subprocess.STDOUT, cwd=cwd)
        processes.append(process)
        command(['bash', '-c', 'source "$1"; bench_register_pid "$2" "$3" "$4"',
                 'register', common / 'lib.sh', state, process.pid, label])
        return process

    def stop(signum, frame):
        raise KeyboardInterrupt('adapter stop requested')
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, stop)
    try:
        for script in ('xdp.sh', 'nic.sh', 'cpu.sh', 'hugepages.sh'):
            command(['bash', common / script, 'snapshot', state])
        command(['bash', common / 'xdp.sh', 'assert-clean', state])
        with (output / 'raw/default-route-before.txt').open('w') as file:
            command(['ip', 'route', 'show', 'default'], stdout=file)
        route = (output / 'raw/default-route-before.txt').read_text()
        for role in ('DUT_AF_XDP', 'DUT_DPDK', 'GEN_AF_XDP', 'GEN_DPDK'):
            if re.search(r'\bdev\s+' + re.escape(config[role]) + r'\b', route):
                raise RuntimeError('benchmark interface carries the default route')
        for script in ('cpu.sh', 'hugepages.sh', 'nic.sh'):
            command(['bash', common / script, 'prepare', state])
        command(['python3', common / 'metadata.py', '--output', output / 'metadata.json',
                 '--benchmark', 'onvm-native-adapter', '--variant', variant,
                 '--frame-size', args.frame_size, '--run', '1'])
        command(['bash', common / 'counters.sh', '--output', output / 'raw/nic-before.json',
                 '--interfaces', config['DUT_DPDK'], config['DUT_AF_XDP'], config['GEN_DPDK'], config['GEN_AF_XDP']])
        prefix = 'p4_adapter_' + str(os.getpid())
        huge = state / 'hugetlbfs'
        # Register both ports before launch so cleanup also covers a partially
        # initialized PMD that attached XDP and failed before readiness.
        for role in ('DUT_DPDK', 'DUT_AF_XDP'):
            command(['bash', common / 'xdp.sh', 'mark-owned', state, config[role]])
        # A core that the manager may assign to a replacement NF. No NF starts on it.
        spare = os.environ.get('BENCH_ADAPTER_SPARE_CORE')
        nf_mask = hex(int(placement['nf_mask'], 16) | (1 << int(spare) if spare else 0))
        port_args = ['--no-pci',
                     '--vdev=net_af_xdp0,iface=' + config['DUT_DPDK'] + ',start_queue=0,queue_count=1',
                     '--vdev=net_af_xdp1,iface=' + config['DUT_AF_XDP'] + ',start_queue=0,queue_count=1']
        primary = spawn(['taskset', '-c', config['DUT_BENCH_CPUS'], 'stdbuf', '-oL', '-eL', manager,
                         '-l', placement['manager_lcores'], '-n', '4', '--master-lcore',
                         placement['manager_master_core'], *port_args, '--proc-type=primary',
                         '--file-prefix=' + prefix, '--huge-dir=' + str(huge), '--socket-mem=0,0,0,1024',
                         '--base-virtaddr=0x7f000000000', '--', '-p', '3', '-n', nf_mask,
                         '-s', 'stdout', '-z', '1', '-v', '3'], output / 'raw/manager.log', 'adapter-primary')
        (output / 'raw/manager.pid').write_text(str(primary.pid) + '\n')
        wait_text(primary, output / 'raw/manager.log', lambda text: 'Finished Process Init.' in text, 'primary')
        children = []
        for nf in reversed(placement['nfs']):
            number = nf['service']
            directory = output / f'raw/nf/{number}'
            directory.mkdir(exist_ok=True)
            child = spawn(['taskset', '-c', config['DUT_BENCH_CPUS'], 'stdbuf', '-oL', '-eL',
                           binaries[nf['binary']], '-l', nf['core'], '-n', '4', '--no-pci',
                           '--proc-type=secondary', '--file-prefix=' + prefix, '--huge-dir=' + str(huge),
                           '--base-virtaddr=0x7f000000000', '--', '-r', number, '-n', number, '-m', '--',
                           *nf['args']], output / f'raw/nf{number}.log', f'adapter-nf-{number}', cwd=directory)
            children.append(child)
            wait_text(child, output / f'raw/nf{number}.log', lambda text: 'Finished Process Init.' in text,
                      f'NF{number}')
        wait_text(primary, output / 'raw/manager.log',
                  lambda text: all(re.search(r',(?:amma_l2fwd|xpm_adapter|payload_scan|aes_encrypt|router),[0-9]+,' + str(nf['service']) + ',', text)
                                   for nf in placement['nfs']), 'registered services')
        with (output / 'raw/processes-ready.txt').open('w') as file:
            command(['ps', '-e', '-o', 'pid=,ppid=,comm=,args='], stdout=file)
        stops = [value for child in reversed(children) for value in ('--stop-pid', str(child.pid))]
        command(['python3', ROOT / 'bench/paper/measure_point.py', '--output', output,
                 '--duration', args.duration, '--frame-size', args.frame_size, '--rate-pps', args.rate_pps,
                 *stops, '--stop-pid', primary.pid])
        for process in processes:
            if process.wait(timeout=5) != 0:
                raise RuntimeError('adapter system exited nonzero')
        completed = True
    finally:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        for process in reversed(processes):
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
        command(['bash', common / 'cleanup.sh', state])
        if pmd_evidence is not None:
            pmd_build.annotate(output, pmd_evidence, require_diag=completed)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
