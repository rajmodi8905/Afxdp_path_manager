"""Explicit fixed-budget core placement for review experiment 2.

These plans describe the new sweep, not the placement of experiment 1.
One native NF uses the existing integrated RX/NF fast path on CPU24.
"""

VARIANTS = {
    'native': 'combined_manager_native_only',
    'onvm': 'combined_manager_onvm_only',
    'mixed-o2a': 'zero_copy_ipc_o2a',
}
DUT_CPUS = set(range(8, 16)) | set(range(24, 32))
GEN_CPUS = set(range(1, 8)) | set(range(16, 24))


def counts(kind, length):
    if kind not in VARIANTS or not isinstance(length, int) or not 1 <= length <= 8:
        raise ValueError('expected native/onvm/mixed-o2a with 1..8 total NFs')
    if kind == 'mixed-o2a':
        if length < 2:
            raise ValueError('a crossing requires at least one NF in each domain')
        return length // 2, length - length // 2
    return (length, 0) if kind == 'native' else (0, length)


def plan(kind, length):
    native, onvm = counts(kind, length)
    cores = list(range(8, 16))
    native_cores = cores[:native]
    onvm_cores = cores[native:native + onvm]
    roles = {'manager': 27, 'irq': 31}
    if native:
        roles['native-rx'] = 24
        if native > 1:
            roles['native-tx'] = 25
            roles.update({f'native-nf-{i + 1}': c for i, c in enumerate(native_cores)})
    if onvm:
        roles.update({'onvm-rx': 28, 'onvm-tx': 29})
        roles.update({f'onvm-nf-{i + 1}': c for i, c in enumerate(onvm_cores)})
    if len(roles.values()) != len(set(roles.values())):
        raise ValueError('active DUT roles overlap')
    if not set(roles.values()) <= DUT_CPUS or DUT_CPUS & GEN_CPUS:
        raise ValueError('DUT/source budget overlap or role outside budget')
    # With seven source queues the generator pins TX on 16..22 and RX on
    # 1..7, with the master on 23. Keep all these separate from the DUT.
    source_roles = set(range(1, 8)) | set(range(16, 24))
    if not source_roles <= GEN_CPUS or source_roles & DUT_CPUS:
        raise ValueError('source worker outside its declared budget')
    return {
        'kind': kind, 'variant': VARIANTS[kind], 'length': length,
        'native_nfs': native, 'onvm_nfs': onvm, 'active_roles': roles,
        'native_nf_cores': native_cores, 'onvm_nf_cores': onvm_cores,
        'dut_cpu_budget': '8-15,24-31', 'generator_cpu_budget': '1-7,16-23',
        'manager_core': 27, 'eal_master_core': 24, 'irq_core': 31,
        'generator_queues': 7, 'generator_master_core': 23,
        'placement_note': 'NF workers on NUMA1; NIC/UMEM on NUMA3. '
                          'Native length 1 executes inside RX on CPU24. '
                          'All lengths have the same enabled CPU budgets; '
                          'active worker counts grow with length.',
    }


def all_plans():
    return [plan(kind, length) for kind in VARIANTS for length in range(1, 9)
            if kind != 'mixed-o2a' or length >= 2]
