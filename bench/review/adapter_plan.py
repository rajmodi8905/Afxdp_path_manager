"""P4 placement: XPM O2A versus the stock-ONVM native-function adapter.

All three systems use the crossing (paired) profile of the loss/load
campaign: DUT CPUs 23-31 on the NIC's NUMA node, generator CPUs 1-22, one
queue per port, both ports' queue IRQs on CPU 23, ingress DUT_DPDK, egress
DUT_AF_XDP, 2 ONVM-side NFs then 2 native functions, 4 hops.

XPM O2A (bench/manager/combined/run.sh defaults): manager 23, port0 RX 24,
port0 TX 25, native NFs 26,27, port1 RX 28, port1 TX 29, ONVM NFs 30,31.

Adapter: the pristine ONVM manager with three EAL lcores 24,25,28 runs its
stats/master thread on 24, its single TX thread on 25 and its RX thread on 28
(pinned ONVM launches TX before RX). One TX thread is the most the
one-queue-per-port AF_XDP PMD allows (each ONVM TX thread owns a queue on
every port). ONVM NFs keep XPM's ONVM NF cores 30,31; the dedicated adapter
NFs use XPM's native NF cores 26,27. CPU 23 handles IRQs, and CPU 29
is unused. The master stays on NUMA node 3 with the PMD memory and NF
memzones. The dedicated adapter has six busy-polling workers and the
fused adapter has four, within the same CPU budget.
"""
import os
from pathlib import Path

DUT_CPUS = '23-31'
GEN_CPUS = '1-22'
IRQ_CPU = 23
MODES = {'dedicated': 'onvm_native_adapter', 'fused': 'onvm_native_adapter_fused'}
PATH_IDS = {'onvm_native_adapter': 13, 'onvm_native_adapter_fused': 14}
XPM_VARIANT = 'zero_copy_ipc_o2a'
NATIVE_TYPE = 'simple_forward'   # the native NF XPM's O2A chain runs
# The scan, encrypt and monitor chain of XPM's e5_throughput_o2a: the unmodified
# upstream payload_scan and aes_encrypt, then two native flow monitors. The fused
# adapter runs both monitors in one process, because aes_encrypt stays unmodified.
WORKLOAD_MODES = {'dedicated': 'e5_adapter_dedicated', 'fused': 'e5_adapter_fused'}
WORKLOAD_PATH_IDS = {'e5_adapter_dedicated': 23, 'e5_adapter_fused': 24}
WORKLOAD_XPM_VARIANT = 'e5_throughput_o2a'
WORKLOAD_NATIVE_TYPE = 'flow_monitor'
WORKLOAD_SIGNATURE = 'E5-BLOCK'


# Layouts with the shared interrupt core on the NIC's NUMA node. CPUs 24-25, 26-27, 28-29
# and 30-31 share an L3 cache in pairs. Each entry gives the interrupt CPU and the threads
# that leave their usual CPU (usual -> new). BENCH_ADAPTER_LAYOUT selects one.
LAYOUTS = {'irq-beside-rx': (29, {}),
           'irq-beside-tx': (24, {24: 29}),
           'irq-beside-native': (27, {27: 29}),      # in the fused adapter this pair has no other thread
           'irq-beside-onvm': (31, {31: 29}),
           'rx-beside-tx': (29, {24: 28, 25: 24, 28: 25})}


WORKLOAD_SECOND = {'aes_encrypt': ['-d', '3'],
                   'nf_router': ['-f', str(Path(__file__).resolve().parents[2] / 'examples/upstream/nf_router/route.conf')]}


def workload_nfs(mode, signature, second):
    monitor = {'binary': 'onvm_native_adapter_nf', 'service': 3, 'core': 26}
    nfs = [{'service': 1, 'core': 30, 'binary': 'payload_scan', 'role': 'onvm-1',
            'args': ['-d', '2', '-i', '-s', signature]},
           {'service': 2, 'core': 31, 'binary': second, 'role': 'onvm-2', 'args': WORKLOAD_SECOND[second]}]
    last = ['--out-port', '1', '--pool-sample-ms', '10']
    if mode == 'fused':
        return nfs + [dict(monitor, role='native-1+native-2',
                           args=['--native', WORKLOAD_NATIVE_TYPE + ',' + WORKLOAD_NATIVE_TYPE, *last])]
    return nfs + [
        dict(monitor, role='native-1', args=['--native', WORKLOAD_NATIVE_TYPE, '--next-service', '4']),
        dict(monitor, service=4, core=27, role='native-2',
             args=['--native', WORKLOAD_NATIVE_TYPE, '--first-position', '1', *last])]


def plan(mode, workload=False, signature=WORKLOAD_SIGNATURE, second='aes_encrypt'):
    if mode not in MODES:
        raise ValueError('adapter mode must be dedicated or fused')
    nfs = [
        {'service': 1, 'core': 30, 'binary': 'amma_onvm_l2fwd', 'args': ['--next-service', '2'],
         'role': 'onvm-1'},
    ]
    if mode == 'dedicated':
        nfs += [
            {'service': 2, 'core': 31, 'binary': 'amma_onvm_l2fwd', 'args': ['--next-service', '3'],
             'role': 'onvm-2'},
            {'service': 3, 'core': 26, 'binary': 'onvm_native_adapter_nf',
             'args': ['--native', NATIVE_TYPE, '--next-service', '4'], 'role': 'native-1'},
            {'service': 4, 'core': 27, 'binary': 'onvm_native_adapter_nf',
             'args': ['--native', NATIVE_TYPE, '--first-position', '1', '--out-port', '1',
                      '--pool-sample-ms', '10'],
             'role': 'native-2'},
        ]
    else:
        nfs += [
            {'service': 2, 'core': 31, 'binary': 'onvm_native_adapter_nf',
             'args': ['--onvm-hop', '--native', NATIVE_TYPE + ',' + NATIVE_TYPE, '--out-port', '1',
                      '--pool-sample-ms', '10'], 'role': 'onvm-2+native-1+native-2'},
        ]
    if workload:
        nfs = workload_nfs(mode, signature, second)
    layout = os.environ.get('BENCH_ADAPTER_LAYOUT') or None
    if layout and layout not in LAYOUTS:
        raise ValueError('BENCH_ADAPTER_LAYOUT must be one of ' + ', '.join(LAYOUTS))
    irq, moved = LAYOUTS[layout] if layout else (IRQ_CPU, {})
    manager, tx, rx = (moved.get(cpu, cpu) for cpu in (24, 25, 28))
    nfs = [dict(nf, core=moved.get(nf['core'], nf['core'])) for nf in nfs]
    # ONVM gives its TX and then its RX thread the next lcore after the master's, and wraps around.
    if sorted((tx, rx), key=lambda cpu: (cpu < manager, cpu)) != [tx, rx]:
        raise ValueError('ONVM would swap the TX and RX threads in this layout')
    cores = [nf['core'] for nf in nfs]
    roles = {'manager': manager, 'tx': tx, 'rx': rx, 'irq': irq}
    roles.update({nf['role']: nf['core'] for nf in nfs})
    if len(set(cores)) != len(cores) or set(cores) & {manager, tx, rx, irq}:
        raise ValueError('adapter roles overlap')
    variant = (WORKLOAD_MODES if workload else MODES)[mode]
    return {'mode': mode, 'variant': variant, 'path_id': {**PATH_IDS, **WORKLOAD_PATH_IDS}[variant],
            'workload': bool(workload), 'onvm_nfs': 2, 'native_functions': 2, 'hops': 0 if workload else 4, 'nf_processes': len(nfs), 'nfs': nfs,
            'nf_cores': cores, 'nf_mask': hex(sum(1 << core for core in cores)),
            'manager_lcores': ','.join(map(str, sorted((manager, tx, rx)))), 'manager_master_core': manager, 'roles': roles,
            'busy_polling_threads': 2 + len(nfs), 'dut_cpus': DUT_CPUS, 'generator_cpus': GEN_CPUS,
            'ports': {'0': 'DUT_DPDK (ingress, net_af_xdp0)', '1': 'DUT_AF_XDP (egress, net_af_xdp1)'}}


def xpm_roles():
    return {'manager': 23, 'port0-rx': 24, 'port0-tx': 25, 'native-1': 26, 'native-2': 27,
            'port1-rx': 28, 'port1-tx': 29, 'onvm-1': 30, 'onvm-2': 31, 'irq': IRQ_CPU}
