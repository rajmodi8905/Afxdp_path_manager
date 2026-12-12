#!/usr/bin/env python3
"""Summarize the NF-failure series (one ONVM NF signalled mid-measurement per trial).

Usage: nf_failure.py SERIES_DIR OUT_CSV

SERIES_DIR holds series.tsv (written by the series runner) and one point
directory per trial. For every trial this reports whether the manager survived,
whether it restarted the NF, the shutdown frame audit, and the outage implied by
the packets lost at the offered rate.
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


def main():
    series_dir, out = Path(sys.argv[1]), Path(sys.argv[2])
    trials = list(csv.DictReader((series_dir / 'series.tsv').open(), delimiter='\t'))
    rows = []
    for trial in trials:
        point = series_dir / trial['trial']
        summary = json.loads((point / 'measurement-summary.json').read_text())
        log = (point / 'raw/manager.log').read_text(errors='replace')
        audit = frame_audit(log)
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
            'duplicates_or_reordering': summary.get('out_of_order_packets', 0),
        })
    with out.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    outages = [r['outage_ms'] for r in rows]
    print(f"trials={len(rows)} crashes={sum(r['manager_crashed'] for r in rows)} "
          f"restarted={sum(r['nf_restarted'] for r in rows)} "
          f"audit_clean={sum(r['frames_unaccounted'] == 0 and r['frames_overcounted'] == 0 for r in rows)} "
          f"outage_ms median={statistics.median(outages)} min={min(outages)} max={max(outages)}")
    for key in ('TERM', 'KILL'):
        subset = [r['outage_ms'] for r in rows if r['signal'] == key]
        if subset:
            print(f'  SIG{key}: n={len(subset)} median={statistics.median(subset)} '
                  f'min={min(subset)} max={max(subset)} ms')


if __name__ == '__main__':
    main()
