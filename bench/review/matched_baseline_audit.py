"""Actual NF-stage and single RX/TX queue checks for matched baselines."""

import re


def audit_records(records, raw, count, delivered, af_xdp):
    if count not in (1, 2, 3, 4):
        raise ValueError('baseline NF count must be 1..4')
    errors, stages = [], []
    ports = [r for r in records if r.get('baseline_port_configuration')]
    if len(ports) != 1 or ports[0].get('rx_queues') != 1 or ports[0].get('tx_queues') != 1:
        errors.append('matched baseline: exactly one RX/TX queue required')
    expected_driver = 'net_af_xdp' if af_xdp else 'net_mlx5'
    if ports and (ports[0].get('driver') != expected_driver or ports[0].get('port') != 0):
        errors.append('matched baseline: wrong NIC PMD')
    descriptors = [r for r in records if r.get('baseline_descriptor_configuration')]
    if (len(descriptors) != 1 or any(r.get('port') != 0 or r.get('rx_descriptors', 0) < 2048
                                   or r.get('tx_descriptors', 0) <= 0 for r in descriptors)):
        errors.append('matched baseline: RX descriptors do not cover initial fill credits')
    for number in range(1, count + 1):
        path = raw / f'nf{number}.log'
        text = path.read_text(errors='replace') if path.exists() else ''
        matches = re.findall(r'AMMA_NF_FINAL mode=(next|out) destination=(\d+) packets=(\d+) benchmark_packets=(\d+) hop_failures=(\d+)', text)
        if len(matches) != 1:
            errors.append(f'matched baseline: NF{number} final evidence absent/duplicated')
            continue
        mode, destination, packets, benchmark, failures = matches[0]
        mode_expected = 'out' if number == count else 'next'
        destination_expected = 0 if number == count else number + 1
        if mode != mode_expected or int(destination) != destination_expected:
            errors.append(f'matched baseline: NF{number} wrong forwarding step')
        if min(int(packets), int(benchmark)) < delivered or int(failures) != 0:
            errors.append(f'matched baseline: NF{number} packet/hop coverage failed')
        stages.append({'nf': number, 'mode': mode, 'destination': int(destination),
                       'packets': int(packets), 'benchmark_packets': int(benchmark), 'hop_failures': int(failures)})
    sockets = [r for r in records if r.get('af_xdp_pmd_socket')]
    if af_xdp:
        created = [r for r in sockets if r.get('phase') == 'created']
        retired = [r for r in sockets if r.get('phase') in ('before-delete', 'process-exit')]
        if (len(sockets) != 2 or len(created) != 1 or len(retired) != 1
                or created[0].get('fd', -1) < 0 or created[0].get('fd') != retired[0].get('fd')):
            errors.append('matched baseline: XSK setup/teardown evidence absent')
        for record in sockets:
            if not all(record.get(key) is True for key in ('options_supported', 'zero_copy', 'statistics_supported')):
                errors.append('matched baseline: NIC XSK zero-copy/health inactive')
            if any(record.get(key) != 0 for key in ('rx_invalid_descs', 'tx_invalid_descs')):
                errors.append('matched baseline: invalid XSK descriptors')
    elif sockets:
        errors.append('matched baseline: physical PMD unexpectedly created an XSK')
    return sorted(set(errors)), {'nf_count': count, 'delivered_including_warmup': delivered,
                                'ports': ports, 'descriptors': descriptors, 'nf_stages': stages,
                                'xsk': sockets, 'driver': 'net_af_xdp' if af_xdp else 'mlx5'}
