"""Per-point audit of the P4 adapter systems (onvm_native_adapter[_fused]).

Called by bench/paper/measure_point.py after the DUT stopped. Every check
must pass for the point to count: both AF_XDP PMD ports configured with one
RX/TX queue, NIC zero-copy XSKs healthy, every NF's forwarding step and
packet/hop coverage, every native stage's coverage with no hop failure, no
unsupported or foreign-pool mbuf (the PMD TX zero-copy condition), and,
when the fixed-txpath diagnostic PMD build ran, no copied TX mbuf.
"""

import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from adapter_plan import plan, MODES, WORKLOAD_MODES

STRAY_FRAMES = 16   # per trial, against at least 100,000 test packets
VARIANT_MODES = {variant: mode for modes in (MODES, WORKLOAD_MODES) for mode, variant in modes.items()}
FINAL = re.compile(r'AMMA_NF_FINAL mode=(next|out) destination=(\d+) packets=(\d+) '
                   r'benchmark_packets=(\d+) hop_failures=(\d+)')


def json_lines(path):
    records = []
    text = path.read_text(errors='replace') if path.exists() else ''
    for line in text.splitlines():
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(entry, dict):
            records.append(entry)
    return records, text


def audit_upstream_nf(nf, text, delivered, errors):
    """Exit summary of an unmodified upstream NF (stock onvm_nflib)."""
    number = nf['service']
    fields = {}
    for key, label in (('tag', 'NF tag'), ('service', 'NF service ID'), ('received', 'RX total'),
                       ('to_nf', 'NF sent to NF'), ('dropped', 'NF dropped')):
        found = re.findall(rf'^{label}:\s*(\S+)\s*$', text, re.M)
        fields[key] = found[-1] if found else None
    if fields['tag'] != {'nf_router': 'router'}.get(nf['binary'], nf['binary']) or fields['service'] != str(number):
        errors.append(f'adapter: NF{number} is not {nf["binary"]}, or its exit summary is absent')
        return {'service': number}
    counts = {key: int(fields[key]) if (fields[key] or '').isdigit() else -1
              for key in ('received', 'to_nf', 'dropped')}
    if min(counts['received'], counts['to_nf']) < delivered:
        errors.append(f'adapter: NF{number} packet coverage failed')
    # The scanner filters on purpose. The router drops frames without an IPv4 header, and the switch of the
    # NIC sends one now and then. A dropped test packet still fails the coverage check above.
    allowed = STRAY_FRAMES if nf['binary'] == 'nf_router' else 0
    if nf['binary'] != 'payload_scan' and not 0 <= counts['dropped'] <= allowed:
        errors.append(f'adapter: NF{number} dropped packets by action')
    return {'service': number, 'binary': nf['binary'], 'core': nf['core'], **counts}


def audit_nf(nf, raw, delivered, errors, workload=False):
    number = nf['service']
    records, text = json_lines(raw / f'nf{number}.log')
    args = nf['args']
    if nf['binary'] in ('payload_scan', 'aes_encrypt', 'nf_router'):
        return audit_upstream_nf(nf, text, delivered, errors)
    mode = 'next' if '--next-service' in args else 'out'
    destination = int(args[args.index('--next-service' if mode == 'next' else '--out-port') + 1])
    finals = FINAL.findall(text)
    if len(finals) != 1:
        errors.append(f'adapter: NF{number} final evidence absent/duplicated')
        return {'service': number}
    f_mode, f_destination, packets, benchmark, failures = finals[0]
    if f_mode != mode or int(f_destination) != destination:
        errors.append(f'adapter: NF{number} wrong forwarding step')
    # IPv4/UDP frames carry no benchmark hop field, so only packets are counted.
    if min(int(packets), int(packets if workload else benchmark)) < delivered or int(failures) != 0:
        errors.append(f'adapter: NF{number} packet/hop coverage failed')
    stage = {'service': number, 'binary': nf['binary'], 'core': nf['core'], 'mode': mode,
             'destination': destination, 'packets': int(packets), 'benchmark_packets': int(benchmark),
             'hop_failures': int(failures)}
    if nf['binary'] != 'onvm_native_adapter_nf':
        return stage
    hosts = [r for r in records if r.get('xpm_adapter_nf') is True]
    if len(hosts) != 1:
        errors.append(f'adapter: NF{number} adapter evidence absent/duplicated')
        return stage
    host = hosts[0]
    types = args[args.index('--native') + 1].split(',')
    if (host.get('service') != number or host.get('mode') != mode or host.get('destination') != destination
            or host.get('onvm_hop') is not ('--onvm-hop' in args) or len(host.get('stages', [])) != len(types)):
        errors.append(f'adapter: NF{number} configuration differs from the plan')
    for field in ('onvm_hop_failures', 'unsupported_mbuf', 'foreign_pool'):
        if host.get(field) != 0:
            errors.append(f'adapter: NF{number} {field}')
    first = int(args[args.index('--first-position') + 1]) if '--first-position' in args else 0
    for position, (entry, kind) in enumerate(zip(host.get('stages', []), types), first):
        if entry.get('type') != kind or entry.get('position') != position:
            errors.append(f'adapter: NF{number} stage {position} identity differs')
        covered = entry.get('packets', 0) if workload else min(entry.get('packets', 0), entry.get('benchmark_packets', 0))
        if covered < delivered:
            errors.append(f'adapter: NF{number} stage {position} coverage failed')
        if entry.get('hop_failures') != 0 or entry.get('outside_umem') != 0:
            errors.append(f'adapter: NF{number} stage {position} hop/UMEM failure')
    stage['adapter'] = host
    pools = [r for r in records if r.get('xpm_adapter_pool') is True]
    if '--pool-sample-ms' in args:
        if len(pools) != 1 or pools[0].get('samples', 0) < 1:
            errors.append(f'adapter: NF{number} pool occupancy evidence absent')
        else:
            stage['pool_occupancy'] = pools[0]
    return stage


def audit_records(records, raw, variant, delivered, frame_size=None):
    if variant not in VARIANT_MODES:
        raise ValueError('not an adapter variant: ' + variant)
    workload = variant in WORKLOAD_MODES.values()
    placement = plan(VARIANT_MODES[variant], workload, second=os.environ.get('BENCH_E5_SECOND_NF', 'aes_encrypt'))
    raw = Path(raw)
    errors = []
    ports = [r for r in records if r.get('baseline_port_configuration')]
    if (sorted(r.get('port') for r in ports) != [0, 1]
            or any(r.get('driver') != 'net_af_xdp' or r.get('rx_queues') != 1 or r.get('tx_queues') != 1
                   for r in ports)):
        errors.append('adapter: two net_af_xdp ports with one RX/TX queue each required')
    descriptors = [r for r in records if r.get('baseline_descriptor_configuration')]
    if (sorted(r.get('port') for r in descriptors) != [0, 1]
            or any(r.get('rx_descriptors', 0) < 2048 or r.get('tx_descriptors', 0) <= 0 for r in descriptors)):
        errors.append('adapter: RX descriptors do not cover initial fill credits')
    geometry = [r for r in records if r.get('baseline_packet_pool_geometry')]
    if len(geometry) != 1 or geometry[0].get('chunks') != 1 or geometry[0].get('base_page_aligned') is not True:
        errors.append('adapter: packet pool is not one page-aligned region')
    sockets = [r for r in records if r.get('af_xdp_pmd_socket')]
    created = [r for r in sockets if r.get('phase') == 'created']
    retired = [r for r in sockets if r.get('phase') in ('before-delete', 'process-exit')]
    if (len(created) != 2 or len(retired) != 2 or len(sockets) != 4
            or sorted(r.get('fd') for r in created) != sorted(r.get('fd') for r in retired)
            or any(r.get('fd', -1) < 0 for r in created)):
        errors.append('adapter: XSK setup/teardown evidence absent')
    for record in sockets:
        if not all(record.get(key) is True for key in ('options_supported', 'zero_copy', 'statistics_supported')):
            errors.append('adapter: NIC XSK zero-copy/health inactive')
        if any(record.get(key) != 0 for key in ('rx_invalid_descs', 'tx_invalid_descs')):
            errors.append('adapter: invalid XSK descriptors')
    stages = [audit_nf(nf, raw, delivered, errors, workload) for nf in placement['nfs']]
    tx_path = [r for r in records if r.get('af_xdp_pmd_tx_path') is True]
    tx_zero_copy = 'not instrumented (timing build)'
    if tx_path:
        egress = [r for r in tx_path if r.get('port_id') == 1]
        pools = {(r.get('umem_pool'), r.get('umem_pool_ptr'), r.get('umem_buffer')) for r in tx_path}
        if len(tx_path) != 2 or len(egress) != 1 or len(pools) != 1:
            errors.append('adapter: ports did not register one shared UMEM pool')
        if any(r.get('copied') != 0 for r in tx_path):
            errors.append('adapter: PMD TX copied mbufs')
        if egress and egress[0].get('direct', 0) < delivered:
            errors.append('adapter: egress TX did not cover delivered packets')
        tx_zero_copy = 'verified' if not any(e.startswith('adapter: PMD TX') or 'UMEM pool' in e
                                             for e in errors) else 'failed'
    evidence = {'variant': variant, 'mode': placement['mode'], 'delivered_including_warmup': delivered,
                'frame_size': frame_size, 'ports': ports, 'descriptors': descriptors,
                'packet_pool_geometry': geometry, 'xsk': sockets, 'nf_stages': stages,
                'tx_path': tx_path, 'tx_zero_copy': tx_zero_copy, 'placement': placement}
    return sorted(set(errors)), evidence
