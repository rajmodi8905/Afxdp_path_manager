#!/usr/bin/python3 -I
"""Read-only: per O2A point -> offered pps, unicast share, ONVM NF instance order, cores."""
import glob, json, os, sys
for root in sys.argv[1:]:
    for p in sorted(glob.glob(root + '/**/point.json', recursive=True), key=os.path.getmtime):
        d = os.path.dirname(p)
        if 'o2a' not in d: continue
        try:
            a = json.load(open(d + '/raw/paper-nic-after.json'))['interfaces']['enp193s0f0np0']['ethtool']['statistics']
            b = json.load(open(d + '/raw/paper-nic-before.json'))['interfaces']['enp193s0f0np0']['ethtool']['statistics']
            phy = a['rx_packets_phy'] - b['rx_packets_phy']; uc = a['rx_vport_unicast_packets'] - b['rx_vport_unicast_packets']
            rows = {}
            for f in ('bridge_stats.csv', 'simple_forward_stats.csv'):
                last = [l for l in open(d + '/raw/' + f) if not l.startswith('NF tag')][-1].split(',')
                rows[last[0].strip()] = (last[1].strip(), last[2].strip(), last[4].strip())
            off = json.load(open(d + '/generator/result.json'))['target_offered_pps']
        except Exception as e:
            continue
        order = 'bridge-first' if rows['bridge'][0] == '1' else 'sf-first'
        print(f"{os.path.basename(d)[:34]:34} {int(off):>8} share={uc/phy:.3f} {order} bridge(inst,svc,core)={rows['bridge']} sf={rows['simple_forward']}")
