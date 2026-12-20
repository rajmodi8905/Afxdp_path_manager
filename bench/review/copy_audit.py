"""Workload and copy-mechanism checks for the historical two-NF baseline."""


OWNERSHIP = (
    'invalid_frame_returns', 'duplicate_frame_returns', 'wrong_slice_returns',
    'illegal_frame_transitions', 'kernel_rx_invalid_descs', 'kernel_tx_invalid_descs',
)


def audit_records(records, delivered, frame_size):
    errors = []
    sockets = [r for r in records if 'port' in r]
    if not sockets or {r['port'] for r in sockets} != {'port1'}:
        errors.append('copy audit: expected only the ONVM port')
    for record in sockets:
        if record.get('zero_copy') is not True:
            errors.append('copy audit: NIC XSK zero-copy inactive')
        for field in OWNERSHIP:
            if record.get(field) != 0:
                errors.append('copy audit: ownership ' + field)
    audits = [r for r in records if r.get('onvm_only_audit')]
    expected = dict(passed=True, port0_enabled=False, native_rx_workers=0,
                    native_tx_workers=0, native_nf_instances=0,
                    port1_rx_workers=1, port1_tx_workers=1, onvm_nf_processes=2)
    if not audits or any(audits[-1].get(field) != value for field, value in expected.items()):
        errors.append('copy audit: two-NF isolated workload invariant failed')
    final = max(sockets, key=lambda r: r.get('rx_packets', -1)) if sockets else {}
    for field in ('rx_packets', 'tx_packets', 'copy_rx_packets', 'copy_tx_packets'):
        if not isinstance(final.get(field), int) or final[field] < delivered:
            errors.append('copy audit: packet coverage ' + field)
    for field in ('copy_rx_bytes', 'copy_tx_bytes'):
        if not isinstance(final.get(field), int) or final[field] < delivered * (frame_size - 4):
            errors.append('copy audit: byte coverage ' + field)
    stages = {}
    for record in records:
        if 'onvm_nf' in record:
            key = record['onvm_nf']
            if key not in stages or record.get('rx_packets', -1) >= stages[key].get('rx_packets', -1):
                stages[key] = record
    if set(stages) != {1, 2}:
        errors.append('copy audit: expected two real ONVM NF identities')
    for key, record in stages.items():
        for field in ('rx_packets', 'tx_packets'):
            if not isinstance(record.get(field), int) or record[field] < delivered:
                errors.append(f'copy audit: NF {key} coverage {field}')
    return sorted(set(errors)), {
        'mechanism': 'NIC XSK zero-copy; copying at UMEM/DPDK conversion in both directions',
        'delivered_including_warmup': delivered, 'frame_size_including_fcs': frame_size,
        'workload_audit': audits[-1] if audits else None, 'final_socket': final,
        'stages': list(stages.values()),
        'limits': 'Old copy baseline exposes healthy ownership counters, not the pinned-mbuf shutdown conservation audit of the zero-copy implementation.',
    }
