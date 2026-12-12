"""Read-only reconstruction from frozen experiment-1 evidence; CPU0 only."""
import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--source', type=Path, required=True, help='completed raw loss/load acquisition directory')
parser.add_argument('--output', type=Path, required=True, help='separate existing published snapshot directory')
args = parser.parse_args()
BASE, PUBLIC = args.source.resolve(), args.output.resolve()
if BASE == PUBLIC or BASE in PUBLIC.parents:
    raise ValueError('Export must not write inside the raw acquisition tree')

def require(value, message):
    if not value:
        raise ValueError(message)

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def save(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + '\n')

state = json.loads((BASE / 'campaign-status.json').read_text())
published = json.loads((PUBLIC / 'campaign-status.json').read_text())
selected = {r['relative'] for r in published['points']}
history = []
for record in state['points']:
    evidence = BASE / record['relative'] / record['evidence_file']
    require(digest(evidence) == record['evidence_sha256'], 'Evidence changed: ' + str(evidence))
    point = record.get('result')
    entry = {k: record[k] for k in ('relative', 'identity', 'classification',
             'returncode', 'evidence_file', 'evidence_sha256')}
    entry['selected_in_export'] = record['relative'] in selected
    if point is not None:
        entry['measurement'] = {k: point.get(k) for k in (
            'offered_packets', 'received_packets', 'loss_pct', 'duration_seconds',
            'correctness_pass', 'generator_rate_pass', 'cleanup_verified', 'errors')}
        require(abs((point['offered_packets'] - point['received_packets'])
                    * 100 / point['offered_packets'] - point['loss_pct']) < 1e-9,
                'History loss does not match counts')
    else:
        failure = json.loads(evidence.read_text())
        entry['failure'] = {k: failure.get(k) for k in (
            'reason', 'cleanup_verified', 'eligible_for_selection')}
    history.append(entry)
save(PUBLIC / 'search-history.json', dict(
    exported_utc=datetime.now(timezone.utc).isoformat(),
    source_campaign=str(BASE), acquisition_points=len(history),
    selected_points=len(selected), points=history, cases=state['cases'],
    scope='All attempted point identities and measured losses, including failed/censored acquisition and rejected confirmation groups. Valid means acquisition-valid, not threshold-passing. Raw files for unselected points remain on the server.'))

directory = PUBLIC / 'investigation'
directory.mkdir(exist_ok=True)
crossing = [r for r in state['points'] if r['identity'][0] == 'zero_copy_ipc_o2a'
            and r.get('result') is not None]
rows = []
for record in crossing:
    q = record['result']
    rows.append(dict(point=record['relative'], frame_size=record['identity'][1],
        phase=record['identity'][4], repetition=record['identity'][5],
        duration_seconds=q['duration_seconds'], requested_pps=record['identity'][2],
        offered_packets=q['offered_packets'], received_packets=q['received_packets'],
        missing_packets=q['offered_packets'] - q['received_packets'], loss_pct=q['loss_pct'],
        missing_per_second=(q['offered_packets'] - q['received_packets']) / q['duration_seconds'],
        received_pps=q['received_packets'] / q['duration_seconds'],
        classification=record['classification'], point_sha256=record['evidence_sha256']))
with (directory / 'o2a-loss-vs-rate.csv').open('w') as stream:
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)

representatives = [
    'points/zero_copy_ipc_o2a/64/00614-survey-944223-r1',
    'points/zero_copy_ipc_o2a/64/00615-survey-472111-r1',
    'points/zero_copy_ipc_o2a/64/00616-survey-236055-r1',
    'points/zero_copy_ipc_o2a/64/00657-pdr-182535-r1',
    'points/zero_copy_ipc_o2a/64/00669-pdr-refine-165820-r1']
evidence = []
for relative in representatives:
    folder = BASE / relative
    generator = json.loads((folder / 'generator/result.json').read_text())
    records = []
    for line in (folder / 'raw/manager.log').read_text().splitlines():
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            records.append(value)
    def last(key, value):
        return [r for r in records if r.get(key) == value][-1]
    before = json.loads((folder / 'raw/paper-nic-before.json').read_text())['interfaces']
    after = json.loads((folder / 'raw/paper-nic-after.json').read_text())['interfaces']
    physical = {}
    for iface in before:
        a = before[iface]['ethtool']['statistics']
        z = after[iface]['ethtool']['statistics']
        physical[iface] = {k: z[k] - a[k] for k in (
            'rx_packets_phy', 'tx_packets_phy', 'rx_discards_phy', 'tx_discards_phy',
            'rx_crc_errors_phy', 'rx_out_of_buffer') if k in a and k in z}
    flows = json.loads((folder / 'generator/flow-results.json').read_text())
    missing_by_decile = [0] * 10
    trailing_missing = 0
    bitmap_missing = 0
    for flow in flows:
        count, start = flow['offered_packets'], flow['warmup_offered_packets']
        seen = (int.from_bytes((folder / 'generator' / flow['bitmap']).read_bytes(), 'little')
                >> start) & ((1 << count) - 1)
        require(seen.bit_count() == flow['received_packets'], 'Bitmap/flow mismatch')
        trailing_missing += count - seen.bit_length()
        bitmap_missing += count - seen.bit_count()
        for i in range(10):
            lo, hi = count * i // 10, count * (i + 1) // 10
            missing_by_decile[i] += hi - lo - ((seen >> lo) & ((1 << (hi - lo)) - 1)).bit_count()
    require(bitmap_missing == generator['offered_packets'] - generator['received_packets'],
            'Bitmap/generator mismatch')
    item = dict(point=relative,
        measured_offered=generator['offered_packets'], measured_received=generator['received_packets'],
        measured_missing=bitmap_missing,
        lifetime_offered=generator['offered_packets'] + generator['warmup_offered_packets'],
        lifetime_collector_received=generator['received_packets'] + generator['warmup_received_packets'],
        lifetime_native_nf0_benchmark=last('native_nf', 0)['benchmark_packets'],
        lifetime_native_nf1_benchmark=last('native_nf', 1)['benchmark_packets'],
        final_port0=last('port', 'port0'), final_port1=last('port', 'port1'),
        final_crossing=last('crosschain_ready', True), physical_deltas=physical,
        measured_missing_by_sequence_decile=missing_by_decile,
        measured_trailing_missing_after_last_received_sequence=trailing_missing,
        bitmap_window_note='Sequence-rank bins, not timestamped loss intervals; no inference that a gap is a timed stall.',
        counter_window_note='Lifetime counters include warmup/drain/shutdown; physical counters include ambient packets. These do not uniquely identify controlled packets or locate measured-phase loss.',
        sha256={name: digest(folder / name) for name in (
            'generator/result.json', 'generator/flow-results.json', 'raw/manager.log',
            'raw/paper-nic-before.json', 'raw/paper-nic-after.json')})
    evidence.append(item)
save(directory / 'o2a-counter-reconciliation.json', evidence)
save(directory / 'validation.json', dict(
    recorded_utc=datetime.now(timezone.utc).isoformat(),
    verified_historical_evidence_digests=len(history),
    o2a_loss_curve_points=len(rows), reconciled_points=len(evidence),
    source='Offline inspection only, pinned CPU0; no new hardware run or active-source changes.',
    diagnosis='End-to-end loss-bound comparison is confirmed. A manager-ring/refill/ownership root cause is not established. Receiver-side accounting and same-window controlled counts require a focused test.'))
print(json.dumps(dict(history_points=len(history), o2a_curve_points=len(rows), reconciled=len(evidence))))
