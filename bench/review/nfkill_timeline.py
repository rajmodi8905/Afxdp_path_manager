#!/usr/bin/env python3
"""Split an ONVM NF-failure outage into detection, reclamation and restart (E6).

Usage:
  nfkill_timeline.py POINT [POINT ...] [--kill-ns NS] [--threshold 0.5] [--json OUT|-]

POINT is a point directory written by run_point.py/measure_point.py (a
directory holding such point directories, e.g. a series directory, is
expanded). Inputs per point directory P:

  P/raw/manager.log    the manager's {"onvm_supervision":true,"event":...}
                       lines, stamped with CLOCK_REALTIME "realtime_ns".
  P/raw/rx-series.csv  optional; the generator's cumulative counters every
                       100 ms, written when the run had BENCH_RX_SERIES=1.
  kill time            first found of: --kill-ns (one point only);
                       P/kill.json or P/raw/kill.json holding
                       {"kill_realtime_ns": N, "signal": "KILL", "pid": N,
                        "nf": "bridge"} (only kill_realtime_ns is required;
                       "kill_realtime_s" with a float is also accepted); or a
                       line of the series runner's per-trial log P.log (a
                       sibling of P) containing kill_realtime_ns=N, optionally
                       with pid=N and SIGKILL/SIGTERM on the same line.
  P/../series.tsv      optional; supplies the trial's signal and NF name.
  P/measurement-summary.json  optional; the run-level outage estimate
                       (lost packets / offered rate) is reported alongside.

Per trial, in milliseconds:
  detection_ms              kill -> nf_exit_detected
  first_reaction_ms         kill -> first manager action (exit detected, or a
                            reclaim the NF's own stop message started: SIGTERM)
  reclaim_ms                reclaim_start -> reclaim_done of the killed service
  exit_to_restart_ms        nf_exit_detected -> restart_spawned
  restart_to_starting_ms    restart_spawned -> nf_starting (replacement's EAL init)
  starting_to_ready_ms      nf_starting -> nf_ready
  restart_to_ready_ms       restart_spawned -> nf_ready
  ready_to_first_packet_ms  nf_ready -> first_packet_after_restart
  kill_to_first_packet_ms   kill -> first_packet_after_restart
  gap_ms                    traffic gap from the receive series: the received
                            deficit (against the pre-kill delivered/offered
                            ratio) of the below-threshold bins and their two
                            neighbours, expressed as time at the offered rate
  gap_start/end_after_kill_ms  gap edges relative to the kill, assuming the
                            traffic stops once and resumes once

Then median and range over trials, overall and per signal. Manager events
are polled about every 10 ms; the series resolution is its sampling interval
(edge bins are interpolated). Times assume the manager and the generator run
on the same host (one CLOCK_REALTIME).
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import statistics
import sys
from pathlib import Path

SIGNALS = {9: 'KILL', 15: 'TERM', 2: 'INT'}
METRICS = (
    'detection_ms', 'first_reaction_ms', 'reclaim_ms', 'frames_reclaimed',
    'exit_to_restart_ms', 'restart_to_starting_ms', 'starting_to_ready_ms',
    'restart_to_ready_ms', 'ready_to_first_packet_ms', 'kill_to_first_packet_ms',
    'gap_ms', 'gap_start_after_kill_ms', 'gap_end_after_kill_ms', 'summary_outage_ms',
)
EVENT = re.compile(r'\{"onvm_supervision":true[^{}]*\}')


def parse_events(text):
    """Supervision events in log order (anything else in the log is ignored)."""
    events = []
    for match in EVENT.finditer(text):
        try:
            record = json.loads(match.group(0))
        except json.JSONDecodeError:
            continue
        if isinstance(record.get('realtime_ns'), int) and isinstance(record.get('event'), str):
            events.append(record)
    return events


def parse_series(text):
    """(realtime_ns, offered_total, received_total) rows of an rx-series.csv."""
    rows = []
    for row in csv.DictReader(text.splitlines()):
        try:
            rows.append((int(row['realtime_ns']),
                         int(row['warmup_offered']) + int(row['measured_offered']),
                         int(row['warmup_received']) + int(row['measured_received'])))
        except (KeyError, TypeError, ValueError):
            continue
    return sorted(rows)


def _signal_name(value):
    if value is None:
        return None
    if isinstance(value, int):
        return SIGNALS.get(value, str(value))
    text = str(value).upper()
    return text[3:] if text.startswith('SIG') else text


def find_kill(point, kill_ns=None):
    """The signal time for this point, or None if no record was found."""
    if kill_ns is not None:
        return {'kill_ns': int(kill_ns), 'source': 'command line'}
    for path in (point / 'kill.json', point / 'raw/kill.json'):
        if path.is_file():
            record = json.loads(path.read_text())
            if 'kill_realtime_ns' in record:
                value = int(record['kill_realtime_ns'])
            else:
                value = round(float(record['kill_realtime_s']) * 1e9)
            return {'kill_ns': value, 'signal': _signal_name(record.get('signal')),
                    'pid': record.get('pid'), 'nf': record.get('nf'), 'source': str(path)}
    log = point.parent / (point.name + '.log')
    if log.is_file():
        for line in log.read_text(errors='replace').splitlines():
            found = re.search(r'kill_realtime_ns=(\d+)', line)
            if not found:
                continue
            pid = re.search(r'\bpid=(\d+)', line)
            signal = re.search(r'\bSIG([A-Z]+)', line)
            return {'kill_ns': int(found.group(1)), 'pid': int(pid.group(1)) if pid else None,
                    'signal': signal.group(1) if signal else None, 'source': str(log)}
    return None


def series_row(point):
    path = point.parent / 'series.tsv'
    if not path.is_file():
        return {}
    for row in csv.DictReader(path.read_text().splitlines(), delimiter='\t'):
        if row.get('trial') == point.name:
            return row
    return {}


def _first(events, name, after=None, before=None, **match):
    for event in events:
        if event['event'] != name:
            continue
        t = event['realtime_ns']
        if after is not None and t < after:
            continue
        if before is not None and t > before:
            continue
        if all(event.get(key) == value for key, value in match.items() if value is not None):
            return event
    return None


def _ms(start, end):
    if start is None or end is None:
        return None
    return round((end - start) / 1e6, 3) + 0.0      # + 0.0: no "-0.0"


def trial_timeline(events, kill=None):
    """Match one failure's events: the exit, its reclaim, restart and recovery."""
    events = sorted(events, key=lambda e: e['realtime_ns'])
    kill_ns = kill['kill_ns'] if kill else None
    exits = [e for e in events if e['event'] == 'nf_exit_detected']
    exit_event = None
    if kill and kill.get('pid'):
        exit_event = next((e for e in exits if e.get('pid') == kill['pid']), None)
    if exit_event is None:
        exit_event = next((e for e in exits if kill_ns is None or e['realtime_ns'] >= kill_ns), None)
    out = {'warnings': [], 'events': {}}
    if exit_event is None:
        out['warnings'].append('no nf_exit_detected event after the kill')
        return out
    service, exit_t = exit_event['service'], exit_event['realtime_ns']
    restart = _first(events, 'restart_spawned', after=exit_t, service=service,
                     previous_pid=exit_event.get('pid'))
    window_start = kill_ns if kill_ns is not None else exit_t - 2_000_000_000
    window_end = restart['realtime_ns'] if restart else exit_t + 5_000_000_000
    reclaim = _first(events, 'reclaim_start', after=window_start, before=window_end, service=service)
    reclaimed = (_first(events, 'reclaim_done', after=reclaim['realtime_ns'], service=service,
                        instance=reclaim.get('instance')) if reclaim else None)
    new_pid = restart.get('pid') if restart else None
    after = restart['realtime_ns'] if restart else None
    starting = _first(events, 'nf_starting', after=after, service=service, pid=new_pid) if restart else None
    ready = _first(events, 'nf_ready', after=after, service=service, pid=new_pid) if restart else None
    first = (_first(events, 'first_packet_after_restart', after=after, service=service, pid=new_pid)
             if restart else None)
    stamps = {'nf_exit_detected': exit_event, 'reclaim_start': reclaim, 'reclaim_done': reclaimed,
              'restart_spawned': restart, 'nf_starting': starting, 'nf_ready': ready,
              'first_packet_after_restart': first}
    out['events'] = {name: e['realtime_ns'] for name, e in stamps.items() if e}
    t = {name: (e['realtime_ns'] if e else None) for name, e in stamps.items()}
    reaction = min(x for x in (t['nf_exit_detected'], t['reclaim_start']) if x is not None)
    out.update(
        service=service, killed_pid=exit_event.get('pid'), new_pid=new_pid,
        exit_signal=_signal_name(exit_event.get('signal')), exit_code=exit_event.get('exit_code'),
        reclaim_cause=reclaim.get('cause') if reclaim else None,
        quiescent=reclaimed.get('quiescent') if reclaimed else None,
        frames_reclaimed=reclaimed.get('frames_reclaimed') if reclaimed else None,
        detection_ms=_ms(kill_ns, t['nf_exit_detected']),
        first_reaction_ms=_ms(kill_ns, reaction),
        reclaim_ms=_ms(t['reclaim_start'], t['reclaim_done']),
        exit_to_restart_ms=_ms(t['nf_exit_detected'], t['restart_spawned']),
        restart_to_starting_ms=_ms(t['restart_spawned'], t['nf_starting']),
        starting_to_ready_ms=_ms(t['nf_starting'], t['nf_ready']),
        restart_to_ready_ms=_ms(t['restart_spawned'], t['nf_ready']),
        ready_to_first_packet_ms=_ms(t['nf_ready'], t['first_packet_after_restart']),
        kill_to_first_packet_ms=_ms(kill_ns, t['first_packet_after_restart']),
    )
    for name, event in stamps.items():
        if event is None:
            out['warnings'].append(f'no {name} event matched')
    if kill_ns is None:
        out['warnings'].append('no kill time: kill-relative metrics omitted')
    return out


def traffic_gap(series, anchor_ns, threshold=0.5, baseline_s=2.0, search_s=10.0):
    """Gap in delivered traffic after anchor_ns from cumulative counter rows."""
    bins = [{'start': t0, 'end': t1, 'offered': o1 - o0, 'received': r1 - r0}
            for (t0, o0, r0), (t1, o1, r1) in zip(series, series[1:]) if t1 > t0]
    if not bins:
        return {'warnings': ['receive series has fewer than two rows']}
    interval_ms = round(statistics.median(b['end'] - b['start'] for b in bins) / 1e6, 3)
    pre = [b for b in bins if anchor_ns - baseline_s * 1e9 <= b['start'] and b['end'] <= anchor_ns
           and b['offered'] > 0]
    if not pre:
        return {'series_interval_ms': interval_ms, 'warnings': ['no pre-kill traffic in the series']}
    ratio = statistics.median(b['received'] / b['offered'] for b in pre)
    if ratio <= 0:
        return {'series_interval_ms': interval_ms, 'warnings': ['no traffic delivered before the kill']}

    def lost(b):
        if b['offered'] <= 0:
            return 0.0
        return min(1.0, max(0.0, 1 - b['received'] / (ratio * b['offered'])))

    def low(b):
        return b['offered'] > 0 and b['received'] < threshold * ratio * b['offered']

    first = next((i for i, b in enumerate(bins) if b['end'] > anchor_ns
                  and b['start'] < anchor_ns + search_s * 1e9 and low(b)), None)
    result = {'series_interval_ms': interval_ms, 'baseline_delivery_ratio': round(ratio, 6),
              'baseline_rx_pps': round(statistics.median(
                  b['received'] * 1e9 / (b['end'] - b['start']) for b in pre)), 'warnings': []}
    if first is None:
        result.update(gap_ms=0.0, gap_bins=0, gap_lost_packets=0, recovered=True)
        return result
    last = first
    while last + 1 < len(bins) and low(bins[last + 1]):
        last += 1
    lo, hi = max(0, first - 1), min(len(bins) - 1, last + 1)
    region = bins[lo:hi + 1]
    lost_ns = sum(lost(b) * (b['end'] - b['start']) for b in region)
    lead_ns = sum(lost(b) * (b['end'] - b['start']) for b in bins[lo:first + 1])
    gap_start = bins[first]['end'] - lead_ns
    recovered = last + 1 < len(bins)
    if not recovered:
        result['warnings'].append('traffic had not recovered by the end of the series')
    result.update(
        gap_ms=round(lost_ns / 1e6, 3), gap_start_ns=round(gap_start), gap_end_ns=round(gap_start + lost_ns),
        gap_bins=last - first + 1, gap_bins_ms=round((bins[last]['end'] - bins[first]['start']) / 1e6, 3),
        gap_lost_packets=round(sum(max(0.0, ratio * b['offered'] - b['received']) for b in region)),
        recovered=recovered)
    return result


def analyze_point(point, kill_ns=None, threshold=0.5):
    point = Path(point)
    trial = {'point': str(point), 'trial': point.name}
    kill = find_kill(point, kill_ns)
    meta = series_row(point)
    log = point / 'raw/manager.log'
    events = parse_events(log.read_text(errors='replace')) if log.is_file() else []
    timeline = trial_timeline(events, kill)
    warnings = timeline.pop('warnings')
    if not log.is_file():
        warnings.insert(0, f'missing {log}')
    trial.update(timeline)
    trial['kill_ns'] = kill['kill_ns'] if kill else None
    trial['kill_source'] = kill['source'] if kill else None
    trial['signal'] = ((kill or {}).get('signal') or meta.get('signal') or timeline.get('exit_signal')
                       or ('TERM' if timeline.get('reclaim_cause') == 'nf_stopping' else None))
    trial['nf'] = (kill or {}).get('nf') or meta.get('nf')
    series_path = point / 'raw/rx-series.csv'
    anchor = kill['kill_ns'] if kill else None
    if anchor is None and timeline.get('events'):
        anchor = min(timeline['events'].values()) - 1_000_000_000
    if series_path.is_file() and anchor is not None:
        gap = traffic_gap(parse_series(series_path.read_text()), anchor, threshold)
        warnings += gap.pop('warnings')
        trial.update(gap)
        if kill and 'gap_start_ns' in gap:
            trial['gap_start_after_kill_ms'] = _ms(kill['kill_ns'], gap['gap_start_ns'])
            trial['gap_end_after_kill_ms'] = _ms(kill['kill_ns'], gap['gap_end_ns'])
    elif not series_path.is_file():
        warnings.append('no raw/rx-series.csv (run without BENCH_RX_SERIES=1)')
    summary_path = point / 'measurement-summary.json'
    if summary_path.is_file():
        summary = json.loads(summary_path.read_text())
        rate = summary.get('offered_mpps', 0) * 1e6
        if rate > 0:
            lost = summary['offered_packets'] - summary['received_packets']
            trial['summary_outage_ms'] = round(lost / rate * 1e3, 3)
    trial['warnings'] = warnings
    return trial


def _stats(values):
    values = [v for v in values if v is not None]
    if not values:
        return {'n': 0, 'median': None, 'min': None, 'max': None}
    return {'n': len(values), 'median': statistics.median(values), 'min': min(values), 'max': max(values)}


def summarize(trials):
    def block(rows):
        return {metric: _stats([row.get(metric) for row in rows]) for metric in METRICS}
    signals = sorted({row['signal'] for row in trials if row.get('signal')})
    groups = {signal: [r for r in trials if r.get('signal') == signal] for signal in signals}
    return {'trials': len(trials), 'all': block(trials),
            'signal_trials': {signal: len(rows) for signal, rows in groups.items()},
            'by_signal': {signal: block(rows) for signal, rows in groups.items()}}


def expand(paths):
    points = []
    for path in map(Path, paths):
        if (path / 'raw/manager.log').is_file() or (path / 'raw').is_dir():
            points.append(path)
            continue
        children = sorted(p for p in path.iterdir() if (p / 'raw').is_dir()) if path.is_dir() else []
        if not children:
            raise SystemExit(f'not a point directory: {path}')
        points += children
    return points


def _fmt(value):
    return '-' if value is None else (f'{value:.1f}' if isinstance(value, float) else str(value))


def render(trials, summary, out=None):
    out = out or sys.stdout
    columns = (('trial', 'trial'), ('signal', 'sig'), ('service', 'svc'), ('detection_ms', 'detect'),
               ('reclaim_ms', 'reclaim'), ('frames_reclaimed', 'frames'),
               ('exit_to_restart_ms', 'exit>spawn'), ('restart_to_ready_ms', 'spawn>ready'),
               ('ready_to_first_packet_ms', 'ready>1st'), ('kill_to_first_packet_ms', 'kill>1st'),
               ('gap_ms', 'gap'), ('summary_outage_ms', 'lost/rate'))
    rows = [[label for _, label in columns]] + [[_fmt(t.get(key)) for key, _ in columns] for t in trials]
    widths = [max(len(row[i]) for row in rows) for i in range(len(columns))]
    print('times in ms; kill = signal sent, 1st = first packet the replacement NF emitted', file=out)
    for row in rows:
        print('  '.join(cell.rjust(width) for cell, width in zip(row, widths)), file=out)
    for trial in trials:
        for warning in trial['warnings']:
            print(f"  {trial['trial']}: {warning}", file=out)
    groups = [('all trials', summary['trials'], summary['all'])] + [
        (f'SIG{signal}', summary['signal_trials'][signal], block)
        for signal, block in summary['by_signal'].items()]
    for name, count, block in groups:
        print(f'\n{name} ({count}): median, range over trials', file=out)
        for metric, stats in block.items():
            if stats['n']:
                print(f"  {metric:26s} {_fmt(stats['median']):>9s}  {_fmt(stats['min'])}"
                      f"..{_fmt(stats['max'])}  (n={stats['n']})", file=out)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('points', nargs='+', type=Path)
    parser.add_argument('--kill-ns', type=int, help='CLOCK_REALTIME ns of the signal (one point only)')
    parser.add_argument('--threshold', type=float, default=0.5,
                        help='a bin is in the gap below this fraction of the pre-kill delivery (default 0.5)')
    parser.add_argument('--json', help="write the per-trial and summary JSON here ('-' for stdout)")
    args = parser.parse_args(argv)
    points = expand(args.points)
    if args.kill_ns is not None and len(points) != 1:
        parser.error('--kill-ns applies to exactly one point')
    if not 0 < args.threshold < 1:
        parser.error('--threshold must be within (0, 1)')
    trials = [analyze_point(p, args.kill_ns, args.threshold) for p in points]
    summary = summarize(trials)
    document = {'schema_version': 1, 'threshold': args.threshold, 'trials': trials, 'summary': summary}
    if args.json == '-':
        json.dump(document, sys.stdout, indent=2, sort_keys=True)
        print()
        return 0
    render(trials, summary)
    if args.json:
        Path(args.json).write_text(json.dumps(document, indent=2, sort_keys=True) + '\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
