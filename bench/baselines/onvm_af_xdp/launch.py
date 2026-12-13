#!/usr/bin/env python3
"""Transactional, matched one-queue OpenNetVM/AF_XDP-PMD launcher."""

import argparse
import os
from pathlib import Path
import re
import resource
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'bench/common'))
from metadata import parse_env
sys.path.insert(0, str(ROOT / 'bench/review'))
from matched_plan import plan
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pmd_build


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
    if not 1 <= args.duration <= 300 or not 64 <= args.frame_size <= 1518 or args.rate_pps <= 0 or args.count != args.rate_pps * args.duration:
        parser.error('invalid point parameters')
    mode = os.environ.get('BENCH_ONVM_PORT_MODE', 'af_xdp')
    if mode not in ('af_xdp', 'mlx5'):
        parser.error('BENCH_ONVM_PORT_MODE must be af_xdp or mlx5')
    count = int(os.environ.get('BENCH_ONVM_NFS', '2'))
    placement = plan('onvm-af-xdp' if mode == 'af_xdp' else 'stock-onvm', count)
    variant = 'upstream_onvm_af_xdp' if mode == 'af_xdp' else 'upstream_open_netvm'
    config_path = Path(os.environ['BENCH_CONFIG'])
    config = parse_env(config_path)
    if config['DUT_BENCH_CPUS'] != placement['dut_cpus'] or config['GEN_BENCH_CPUS'] != placement['generator_cpus']:
        parser.error('use the fixed matched CPU budgets')
    if config['BENCH_QUEUE_COUNT'] != '1':
        parser.error('matched baseline requires one queue')
    build = Path(os.environ.get('ONVM_AFXDP_BUILD_ROOT', ROOT / 'bench/.build/onvm_af_xdp'))
    upstream = build / 'upstream'
    manager = upstream / 'onvm/onvm_mgr/build/onvm_mgr'
    nf = ROOT / 'bench/baselines/open_netvm/build/amma_onvm_l2fwd'
    if not all(path.is_file() for path in (manager, nf, build / 'build-manifest.json')):
        parser.error('run the isolated AF_XDP PMD baseline setup first')
    for directory in (upstream, upstream / 'dpdk'):
        if subprocess.check_output(['git', '-C', str(directory), 'status', '--porcelain'], text=True).strip():
            parser.error('upstream baseline checkout is dirty')
    # Opt-in E2 PMD build (BENCH_ONVM_AFXDP_PMD); unset keeps the stock manager.
    try:
        _, selected, pmd_evidence = pmd_build.select(build, os.environ, mode)
    except pmd_build.BuildError as error:
        parser.error(str(error))
    if pmd_evidence is not None:
        manager = selected
    os.sched_setaffinity(0, {0})
    resource.setrlimit(resource.RLIMIT_MEMLOCK, (resource.RLIM_INFINITY, resource.RLIM_INFINITY))
    common = ROOT / 'bench/common'
    state = output / 'raw/state'
    state.mkdir(parents=True, exist_ok=True)
    (output / 'raw/nf').mkdir(exist_ok=True)
    if pmd_evidence is not None:
        pmd_build.record(output, pmd_evidence)
    completed = False
    environment = dict(os.environ, BENCH_DURATION_SECONDS=str(args.duration),
                       BENCH_CHAIN_LENGTH=str(count), BENCHMARK='matched-open-netvm', VARIANT=variant,
                       BENCH_DUT_IRQ_CPU='29', BENCH_MATCHED_BASELINES='1')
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
        raise KeyboardInterrupt('baseline stop requested')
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
                 '--benchmark', 'matched-open-netvm', '--variant', variant,
                 '--frame-size', args.frame_size, '--run', '1'])
        command(['bash', common / 'counters.sh', '--output', output / 'raw/nic-before.json',
                 '--interfaces', config['DUT_DPDK'], config['GEN_DPDK']])
        prefix = 'matched_onvm_' + str(os.getpid())
        huge = state / 'hugetlbfs'
        # Register before launch so cleanup also covers a partially initialized
        # PMD which attaches XDP and then fails before primary readiness.
        if mode == 'af_xdp':
            command(['bash', common / 'xdp.sh', 'mark-owned', state, config['DUT_DPDK']])
        port_args = ['--no-pci', '--vdev=net_af_xdp0,iface=' + config['DUT_DPDK'] + ',start_queue=0,queue_count=1'] if mode == 'af_xdp' else ['-w', config['DUT_DPDK_PCI']]
        primary = spawn(['taskset', '-c', config['DUT_BENCH_CPUS'], 'stdbuf', '-oL', '-eL', manager,
                         '-l', placement['manager_lcores'], '-n', '4', '--master-lcore', '24',
                         *port_args, '--proc-type=primary', '--file-prefix=' + prefix,
                         '--huge-dir=' + str(huge), '--socket-mem=0,0,0,1024',
                         '--base-virtaddr=0x7f000000000', '--', '-p', '1', '-n', placement['nf_mask'],
                         '-s', 'stdout', '-z', '1', '-v', '3'], output / 'raw/manager.log', 'matched-primary')
        (output / 'raw/manager.pid').write_text(str(primary.pid) + '\n')
        wait_text(primary, output / 'raw/manager.log', lambda text: 'Finished Process Init.' in text, 'primary')
        children = []
        for index in reversed(range(count)):
            number = index + 1
            directory = output / f'raw/nf/{number}'
            directory.mkdir(exist_ok=True)
            child_port_args = ['--no-pci'] if mode == 'af_xdp' else ['-w', config['DUT_DPDK_PCI']]
            forwarding = ['--out-port', '0'] if number == count else ['--next-service', str(number + 1)]
            child = spawn(['taskset', '-c', config['DUT_BENCH_CPUS'], 'stdbuf', '-oL', '-eL', nf,
                           '-l', placement['nf_cores'][index], '-n', '4', *child_port_args,
                           '--proc-type=secondary', '--file-prefix=' + prefix, '--huge-dir=' + str(huge),
                           '--base-virtaddr=0x7f000000000', '--', '-r', number, '-n', number, '-m', '--',
                           *forwarding], output / f'raw/nf{number}.log', f'matched-nf-{number}', cwd=directory)
            children.append(child)
            wait_text(child, output / f'raw/nf{number}.log', lambda text: 'Finished Process Init.' in text, f'NF{number}')
        wait_text(primary, output / 'raw/manager.log',
                  lambda text: all(re.search(r',amma_l2fwd,[0-9]+,' + str(number) + ',', text)
                                   for number in range(1, count + 1)), 'registered services')
        with (output / 'raw/processes-ready.txt').open('w') as file:
            command(['ps', '-e', '-o', 'pid=,ppid=,comm=,args='], stdout=file)
        stops = [value for child in reversed(children) for value in ('--stop-pid', str(child.pid))]
        command(['python3', ROOT / 'bench/paper/measure_point.py', '--output', output,
                 '--duration', args.duration, '--frame-size', args.frame_size, '--rate-pps', args.rate_pps,
                 *stops, '--stop-pid', primary.pid])
        for process in processes:
            if process.wait(timeout=5) != 0:
                raise RuntimeError('matched baseline exited nonzero')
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
