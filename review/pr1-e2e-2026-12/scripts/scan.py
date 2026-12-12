#!/usr/bin/python3 -I
"""Read-only: per point, generator-port unicast share, offered rate, start time."""
import glob, json, os, sys
rows = []
for d in glob.glob(sys.argv[1] + '/**/point.json', recursive=True):
    d = os.path.dirname(d)
    try:
        a = json.load(open(d + '/raw/paper-nic-after.json'))['interfaces']
        b = json.load(open(d + '/raw/paper-nic-before.json'))['interfaces']
        m = json.load(open(d + '/metadata.json'))
    except Exception:
        continue
    def delta(nic, key):
        return a[nic]['ethtool']['statistics'].get(key, 0) - b[nic]['ethtool']['statistics'].get(key, 0)
    phy = delta('enp193s0f0np0', 'rx_packets_phy')
    if phy < 1000: continue
    uc = delta('enp193s0f0np0', 'rx_vport_unicast_packets')
    mt = os.path.getmtime(d + '/metadata.json')
    rows.append((mt, m.get('variant') or d.split('/points/')[-1].split('/')[0], m.get('frame_size'), round(phy / m.get('duration_seconds', 1)) if m.get('duration_seconds') else phy, round(uc / phy, 3), d.split('/')[-1]))
rows.sort()
import time
for r in rows:
    if len(sys.argv) < 3 or sys.argv[2] in str(r[1]):
        print(time.strftime('%m-%d %H:%M', time.gmtime(r[0])), *r[1:])
