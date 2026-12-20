#!/usr/bin/env python3
"""Reconcile O2A lifetime stage counters without mixing counter windows."""

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path


def read(path, expected=None):
    content = path.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    if expected is not None and digest != expected:
        raise ValueError(f'{path}: unexpected content hash')
    return json.loads(content), digest


def nic_deltas(directory, role):
    before, before_sha = read(directory / 'raw/paper-nic-measurement-before.json')
    after, after_sha = read(directory / 'raw/paper-nic-after.json')
    metadata, metadata_sha = read(directory / 'metadata.json')
    interface = metadata['configuration'][role]
    first = before['interfaces'][interface]['ethtool']['statistics']
    last = after['interfaces'][interface]['ethtool']['statistics']
    fields = ('rx_out_of_buffer', 'rx_discards_phy', 'rx0_xsk_buff_alloc_err',
              'rx0_xsk_xdp_drop', 'rx0_xsk_xdp_redirect')
    deltas = {field: last[field] - first[field] if field in last and field in first else None
              for field in fields}
    if any(delta is not None and delta < 0 for delta in deltas.values()):
        raise ValueError(f'{directory}: NIC counter reset or invalid delta')
    return deltas, before_sha, after_sha, metadata_sha


def rows(stage):
    status, _ = read(stage / 'campaign-status.json')
    for record in status['points']:
        variant, size, rate, _, phase, _ = record['identity']
        if (variant != 'zero_copy_ipc_o2a' or size not in (64, 128, 1024)
                or phase not in ('survey', 'pdr') or record['classification'] != 'valid'):
            continue
        directory = stage / record['relative']
        point, _ = read(directory / record['evidence_file'], record['evidence_sha256'])
        raw, raw_sha = read(directory / 'raw/zero-copy-audit.json')
        gen, gen_sha = read(directory / 'generator/result.json')
        wire, wire_sha = read(directory / 'raw/paper-physical-accounting.json')
        if (not raw['passed'] or not point['cleanup_verified'] or not point['generator_rate_pass']
                or gen['offered_packets'] != point['offered_packets']
                or gen['received_packets'] != point['received_packets']):
            raise ValueError(f'{directory}: invalid point or window identity')
        nic, nic_before_sha, nic_after_sha, metadata_sha = nic_deltas(directory, 'DUT_DPDK')
        cross = raw['final_crosschain']
        records = wire['manager_aggregate_records']
        ingress = next(record for record in reversed(records) if record.get('port') == 'port1')
        egress = next(record for record in reversed(records) if record.get('port') == 'port0')
        native = raw['stages']['native_nf']
        sent = gen['offered_packets'] + gen['warmup_offered_packets']
        received = gen['received_packets'] + gen['warmup_received_packets']
        handed_off = cross['benchmark_dpdk_to_afxdp_handoffs']
        yield dict(run=record['relative'], frame_size_fcs_bytes=size, phase=phase,
                   target_pps=rate, offered_pps=point['offered_packets'] / point['duration_seconds'],
                   delivered_pps=point['received_packets'] / point['duration_seconds'],
                   steady_loss_packets=point['offered_packets'] - point['received_packets'],
                   steady_loss_pct=point['loss_pct'], lifetime_offered=sent,
                   lifetime_handoff=handed_off, lifetime_delivered=received,
                   offered_minus_handoff=sent - handed_off, handoff_minus_delivered=handed_off - received,
                   native_last_controlled=native[-1]['benchmark_packets'],
                   o2a_ring_high_water=cross['o2a_ring_high_water'],
                   o2a_ring_full=cross['o2a_ring_full'], o2a_import_drops=cross['o2a_import_drops'],
                   native_drops=sum(nf['drops'] for nf in native),
                   native_rx_ring_full=sum(nf['rx_ring_full'] for nf in native),
                   native_tx_ring_full=sum(nf['tx_ring_full'] for nf in native),
                   ingress_rx_ring_full=ingress['kernel_rx_ring_full'],
                   ingress_fill_ring_empty_descs=ingress['kernel_fill_ring_empty_descs'],
                   ingress_xsk_rx_dropped=ingress['kernel_rx_dropped'],
                   egress_tx_drops=egress['tx_dropped'],
                   egress_outstanding_tx=egress['outstanding_tx'],
                   generator_rx_missed=gen['generator_rx_missed'],
                   generator_tx_shortfall=gen['generator_physical_tx_shortfall'],
                   collector_wire_rx_minus_steady_received=(wire['physical_deltas']['GEN_AF_XDP']['rx_packets_phy']
                                                           - gen['received_packets']),
                   **{f'dut_ingress_{field}': value for field, value in nic.items()},
                   nic_before_sha256=nic_before_sha, nic_after_sha256=nic_after_sha,
                   metadata_sha256=metadata_sha, run_sha256=record['evidence_sha256'], audit_sha256=raw_sha,
                   generator_sha256=gen_sha, wire_sha256=wire_sha)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', type=Path, help='full testbed 01-loss-load directory')
    args = parser.parse_args()
    data = list(rows(args.stage))
    if not data:
        raise SystemExit('No qualifying points')
    writer = csv.DictWriter(sys.stdout, fieldnames=data[0], lineterminator='\n')
    writer.writeheader()
    writer.writerows(data)


if __name__ == '__main__':
    main()
