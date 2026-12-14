#!/usr/bin/env python3
"""Summarize the NF-failure series (one ONVM NF signalled mid-measurement per trial).

Usage: nf_failure.py SERIES_DIR OUT_DIR   (writes nf-failure.csv and failure.tex)

SERIES_DIR holds series.tsv (written by the series runner) and one point
directory per trial. For every trial this reports whether the manager survived,
whether it restarted the NF, the shutdown frame audit, and the outage implied by
the packets lost at the offered rate.

When the manager log carries supervision events ({"onvm_supervision":true,...},
E6 builds) and the point has raw/rx-series.csv (BENCH_RX_SERIES=1), the outage
is also split into the manager's own work (first reaction to the failure, frame
reclamation, respawn) and the replacement NF's start-up, and the manager's first
reaction is placed against the moment delivery stops in the 100 ms receive
series. The series runner's kill time is not used: it is not needed for these
spans, and its log line can be overwritten by the trial's own output.
"""
import csv
import json
import re
import statistics
import sys
from pathlib import Path


def frame_audit(log_text):
    for line in log_text.splitlines():
        if line.startswith('{') and '"frame_audit":true' in line:
            return json.loads(line)
    return None


def supervision_events(log_text):
    events = []
    for line in log_text.splitlines():
        if line.startswith('{"onvm_supervision":true'):
            events.append(json.loads(line))
    return sorted(events, key=lambda e: e['realtime_ns'])


def first(events, name, after=None, **match):
    for event in events:
        if event['event'] != name or (after is not None and event['realtime_ns'] < after):
            continue
        if all(event.get(k) == v for k, v in match.items()):
            return event
    return None


def phases(events):
    """Spans (ms) of the restart of the first NF that failed, or None."""
    react = next((e for e in events if e['event'] in ('reclaim_start', 'nf_exit_detected')), None)
    if react is None:
        return None
    service, t0 = react['service'], react['realtime_ns']
    exit_ = first(events, 'nf_exit_detected', after=t0, service=service)
    reclaim = first(events, 'reclaim_start', after=t0, service=service)
    done = first(events, 'reclaim_done', after=reclaim['realtime_ns'], service=service) if reclaim else None
    spawn = first(events, 'restart_spawned', after=t0, service=service)
    if not (exit_ and done and spawn):
        return None
    starting = first(events, 'nf_starting', after=spawn['realtime_ns'], service=service, pid=spawn['pid'])
    ready = first(events, 'nf_ready', after=starting['realtime_ns'] if starting else t0, service=service)
    packet = first(events, 'first_packet_after_restart', after=t0, service=service)
    if not (starting and ready and packet):
        return None
    ms = lambda a, b: (b - a) / 1e6
    return {'react_ns': t0, 'reclaim_ms': ms(reclaim['realtime_ns'], done['realtime_ns']),
            'frames_reclaimed': done.get('frames_reclaimed'),
            'react_to_spawn_ms': ms(t0, spawn['realtime_ns']),
            'spawn_to_starting_ms': ms(spawn['realtime_ns'], starting['realtime_ns']),
            'react_to_starting_ms': ms(t0, starting['realtime_ns']),
            'starting_to_ready_ms': ms(starting['realtime_ns'], ready['realtime_ns']),
            'ready_to_packet_ms': ms(ready['realtime_ns'], packet['realtime_ns']),
            'react_to_packet_ms': ms(t0, packet['realtime_ns'])}


def reaction_vs_stop(series_csv, react_ns):
    """Manager's first reaction minus the interpolated moment delivery stopped (ms), or None.

    Delivery stops in the first 100 ms bin whose delivered/offered ratio is below half
    the pre-failure ratio; inside that bin the stop is placed where the delivered share
    would run out at the pre-failure ratio."""
    rows = [(int(r['realtime_ns']), int(r['measured_offered']), int(r['measured_received']))
            for r in csv.DictReader(series_csv.open())]
    bins = [(a, b, ob - oa, rb - ra) for (a, oa, ra), (b, ob, rb) in zip(rows, rows[1:]) if ob > oa]
    before = [r / o for a, b, o, r in bins if b < react_ns - 300_000_000]
    if not before:
        return None, None
    ratio = statistics.median(before)
    low = next(((a, b, o, r) for a, b, o, r in bins
                if b > react_ns - 2_000_000_000 and r < 0.5 * ratio * o), None)
    if low is None:
        return None, None
    a, b, o, r = low
    stop = a + min(1.0, r / (ratio * o)) * (b - a)
    return (react_ns - stop) / 1e6, (b - a) / 1e6


def main():
    series_dir, out_dir = Path(sys.argv[1]), Path(sys.argv[2])
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / 'nf-failure.csv'
    trials = list(csv.DictReader((series_dir / 'series.tsv').open(), delimiter='\t'))
    rows = []
    for trial in trials:
        point = series_dir / trial['trial']
        summary = json.loads((point / 'measurement-summary.json').read_text())
        log = (point / 'raw/manager.log').read_text(errors='replace')
        audit = frame_audit(log)
        span = phases(supervision_events(log))
        series = point / 'raw/rx-series.csv'
        react_stop, bin_ms = (reaction_vs_stop(series, span['react_ns'])
                              if span and series.is_file() else (None, None))
        offered, received = summary['offered_packets'], summary['received_packets']
        rate = summary['offered_mpps'] * 1e6
        lost = offered - received
        rows.append({
            'trial': trial['trial'], 'system': trial['variant'], 'signal': trial['signal'],
            'nf': trial['nf'],
            'manager_crashed': int(trial['segv_in_logs']) > 0 or int(trial['new_dmesg_segv']) > 0,
            'nf_restarted': bool(re.search(r'supervised ONVM NF service \d+ exited; restarting', log)),
            'frames_unaccounted': audit['unaccounted'] if audit else None,
            'frames_overcounted': audit['overcounted'] if audit else None,
            'offered_packets': offered, 'received_packets': received, 'lost_packets': lost,
            'outage_ms': round(lost / rate * 1e3, 1),
            'out_of_order_packets': summary.get('out_of_order_packets', 0),
            'pool_frames': audit['frames'] if audit else None,
            **({k: (round(v, 2) if isinstance(v, float) else v) for k, v in span.items() if k != 'react_ns'}
               if span else {}),
            'reaction_minus_stop_ms': None if react_stop is None else round(react_stop, 1),
            'series_bin_ms': None if bin_ms is None else round(bin_ms, 1),
        })
    with out.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        writer.writeheader()
        writer.writerows(rows)
    outages = [r['outage_ms'] for r in rows]
    print(f"trials={len(rows)} crashes={sum(r['manager_crashed'] for r in rows)} "
          f"restarted={sum(r['nf_restarted'] for r in rows)} "
          f"audit_clean={sum(r['frames_unaccounted'] == 0 and r['frames_overcounted'] == 0 for r in rows)} "
          f"outage_ms median={statistics.median(outages)} min={min(outages)} max={max(outages)}")
    values = {
        'nf-trials': len(rows), 'nf-crashes': sum(r['manager_crashed'] for r in rows),
        'nf-restarted': sum(r['nf_restarted'] for r in rows),
        'nf-audit-clean': sum(r['frames_unaccounted'] == 0 and r['frames_overcounted'] == 0 for r in rows),
        'nf-term': sum(r['signal'] == 'TERM' for r in rows), 'nf-kill': sum(r['signal'] == 'KILL' for r in rows),
        'nf-outage-median': f'{statistics.median(outages) / 1e3:.2f}',
        'nf-outage-min': f'{min(outages) / 1e3:.2f}', 'nf-outage-max': f'{max(outages) / 1e3:.2f}',
        'nf-ooo-trials': sum(r['out_of_order_packets'] > 0 for r in rows),
        'nf-ooo-max': max(r['out_of_order_packets'] for r in rows),
        'nf-rate-mpps': f"{rows[0]['offered_packets'] / 30 / 1e6:.0f}",
    }
    for system, short in (('combined_manager_onvm_only', 'onvm'), ('zero_copy_ipc_o2a', 'o2a')):
        pools = {r['pool_frames'] for r in rows if r['system'] == system and r['pool_frames']}
        if len(pools) == 1:
            values[f'nf-pool-{short}'] = f'{pools.pop():,}'.replace(',', '{,}')
    timed = [r for r in rows if 'react_to_packet_ms' in r]
    if len(timed) == len(rows):
        def put(key, field, scale=1.0, digits=0):
            data = [r[field] * scale for r in timed]
            values[f'{key}-median'] = f'{statistics.median(data):.{digits}f}'
            values[f'{key}-min'] = f'{min(data):.{digits}f}'
            values[f'{key}-max'] = f'{max(data):.{digits}f}'
        put('nf-reclaim-ms', 'reclaim_ms', digits=1)
        put('nf-reclaimed', 'frames_reclaimed')
        for key in ('min', 'median', 'max'):
            values[f'nf-reclaimed-{key}'] = f"{int(values[f'nf-reclaimed-{key}']):,}".replace(',', '{,}')
        put('nf-respawn-ms', 'react_to_spawn_ms', digits=1)
        put('nf-spawn-ms', 'spawn_to_starting_ms')
        put('nf-xpm-ms', 'react_to_starting_ms')
        put('nf-idwait-ms', 'starting_to_ready_ms')
        put('nf-runwait-ms', 'ready_to_packet_ms')
        put('nf-library-s', 'react_to_packet_ms', scale=1e-3, digits=2)
        library = [(r['starting_to_ready_ms'] + r['ready_to_packet_ms']) / r['react_to_packet_ms'] for r in timed]
        values['nf-library-share-min'] = f'{100 * min(library):.0f}'
        stops = [r['reaction_minus_stop_ms'] for r in timed if r['reaction_minus_stop_ms'] is not None]
        if len(stops) == len(rows):
            values['nf-react-stop-min'] = f'{min(stops):.0f}'
            values['nf-react-stop-max'] = f'{max(stops):.0f}'
            values['nf-react-before'] = f'{max(0.0, -min(stops)):.0f}'
            values['nf-react-after'] = f'{max(0.0, max(stops)):.0f}'
            values['nf-series-ms'] = f"{statistics.median(r['series_bin_ms'] for r in timed):.0f}"
    (out_dir / 'failure.tex').write_text('% Generated by paper/analysis/nf_failure.py; do not edit.\n' + ''.join(
        f'\\expandafter\\def\\csname res@{k}\\endcsname{{{v}}}\n' for k, v in sorted(values.items())))
    for key in ('TERM', 'KILL'):
        subset = [r['outage_ms'] for r in rows if r['signal'] == key]
        if subset:
            print(f'  SIG{key}: n={len(subset)} median={statistics.median(subset)} '
                  f'min={min(subset)} max={max(subset)} ms')


if __name__ == '__main__':
    main()
