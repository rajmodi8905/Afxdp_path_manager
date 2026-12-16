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
NFs use XPM's native NF cores 26,27. CPUs 23 and 29 stay idle for the
adapter (23 still takes both queue IRQs). The master lcore is 24, not 23:
CPU 23 is on NUMA node 2 and the primary's --socket-mem is node 3 only, so
with master 23 DPDK cannot place the PMD internals or the NF-info memzone
("Failed to init internals"; same placement as the stock-ONVM matched plan) (6 busy-polling threads, fused: 4) against XPM's 8: the adapter is
never given fewer cores than it can use.
"""

DUT_CPUS = '23-31'
GEN_CPUS = '1-22'
IRQ_CPU = 23
MODES = {'dedicated': 'onvm_native_adapter', 'fused': 'onvm_native_adapter_fused'}
PATH_IDS = {'onvm_native_adapter': 13, 'onvm_native_adapter_fused': 14}
XPM_VARIANT = 'zero_copy_ipc_o2a'
NATIVE_TYPE = 'simple_forward'   # the native NF XPM's O2A chain runs


def plan(mode):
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
             'args': ['--native', NATIVE_TYPE, '--out-port', '1', '--pool-sample-ms', '10'],
             'role': 'native-2'},
        ]
    else:
        nfs += [
            {'service': 2, 'core': 31, 'binary': 'onvm_native_adapter_nf',
             'args': ['--onvm-hop', '--native', NATIVE_TYPE + ',' + NATIVE_TYPE, '--out-port', '1',
                      '--pool-sample-ms', '10'], 'role': 'onvm-2+native-1+native-2'},
        ]
    cores = [nf['core'] for nf in nfs]
    roles = {'manager': 24, 'tx': 25, 'rx': 28, 'irq': IRQ_CPU}
    roles.update({nf['role']: nf['core'] for nf in nfs})
    if len(set(cores)) != len(cores) or set(cores) & {24, 25, 28}:
        raise ValueError('adapter roles overlap')
    return {'mode': mode, 'variant': MODES[mode], 'path_id': PATH_IDS[MODES[mode]],
            'onvm_nfs': 2, 'native_functions': 2, 'hops': 4, 'nf_processes': len(nfs), 'nfs': nfs,
            'nf_cores': cores, 'nf_mask': hex(sum(1 << core for core in cores)),
            'manager_lcores': '24,25,28', 'manager_master_core': 24, 'roles': roles,
            'busy_polling_threads': 2 + len(nfs), 'dut_cpus': DUT_CPUS, 'generator_cpus': GEN_CPUS,
            'ports': {'0': 'DUT_DPDK (ingress, net_af_xdp0)', '1': 'DUT_AF_XDP (egress, net_af_xdp1)'}}


def xpm_roles():
    return {'manager': 23, 'port0-rx': 24, 'port0-tx': 25, 'native-1': 26, 'native-2': 27,
            'port1-rx': 28, 'port1-tx': 29, 'onvm-1': 30, 'onvm-2': 31, 'irq': IRQ_CPU}
