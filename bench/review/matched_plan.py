"""One RX queue and one TX queue, with all DUT roles on NIC-local NUMA3."""

NF_CORES = (26, 27, 30, 31)
VARIANTS = {'native': 'combined_manager_native_only', 'onvm': 'combined_manager_onvm_only',
            'stock-onvm': 'upstream_open_netvm', 'onvm-af-xdp': 'upstream_onvm_af_xdp'}


def plan(kind, length):
    if kind not in ('native', 'onvm', 'stock-onvm', 'onvm-af-xdp') or length not in (1, 2, 3, 4):
        raise ValueError('Matched baselines are limited to declared kinds and 1..4 NFs')
    roles = {'manager': 24, 'rx': 28, 'tx': 25, 'irq': 29}
    roles.update({f'nf-{i + 1}': core for i, core in enumerate(NF_CORES[:length])})
    if kind == 'native' and length == 1:
        del roles['nf-1']
        del roles['tx']
        note = 'Native length1 executes inside the combined RX/TX worker on CPU28.'
    else:
        note = 'Dedicated RX, TX and per-NF workers; all active roles on NUMA3.'
    if len(roles.values()) != len(set(roles.values())):
        raise ValueError('Matched core roles overlap')
    return {'kind': kind, 'length': length, 'roles': roles, 'variant': VARIANTS[kind],
            'native_nfs': length if kind == 'native' else 0,
            'onvm_nfs': 0 if kind == 'native' else length,
            'nf_cores': list(NF_CORES[:length]), 'nf_mask': hex(sum(1 << core for core in NF_CORES[:length])),
            'dut_cpus': '24-31', 'generator_cpus': '1-23', 'generator_queues': 11,
            'rx_queues': 1, 'tx_queues': 1, 'manager_lcores': '24,25,28',
            'manager_master_core': 24, 'placement_note': note,
            'stock_thread_order': 'Pinned OpenNetVM launches TX before RX; three manager lcores yield exactly one TX queue.'}


def all_plans():
    return [plan(kind, length) for kind in VARIANTS for length in range(1, 5)]
