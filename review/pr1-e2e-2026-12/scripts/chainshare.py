#!/usr/bin/python3 -I
"""Read-only: per chain case (points/<variant>/<len>/<size>), generator vport/phy share of every point
and of the accepted PDR points."""
import glob, json, os, sys, collections
base = sys.argv[1]
state = json.load(open(base + '/campaign-status.json'))
cases = collections.defaultdict(list)
for p in glob.glob(base + '/points/*/*/*/*/point.json'):
    d = os.path.dirname(p)
    try:
        a = json.load(open(d + '/raw/paper-nic-after.json'))['interfaces']
        b = json.load(open(d + '/raw/paper-nic-before.json'))['interfaces']
    except Exception:
        continue
    st = lambda x: x['enp193s0f0np0']['ethtool']['statistics']
    phy = st(a).get('rx_packets_phy', 0) - st(b).get('rx_packets_phy', 0)
    uc = st(a).get('rx_vport_unicast_packets', 0) - st(b).get('rx_vport_unicast_packets', 0)
    if phy < 1000:
        continue
    key = '/'.join(d.split('/points/')[1].split('/')[:3])
    cases[key].append((uc / phy, os.path.basename(d)))
print('case  pdr_pps  points  min_share  points<0.97  pdr-phase<0.97')
for key in sorted(cases):
    v, n, s = key.split('/')
    c = state['cases'].get(f'{v}/{n}/{s}') or next((c for k, c in state['cases'].items() if k.replace(':', '/') == key), {})
    pdr = (c.get('pdr') or {}).get('rate_pps')
    shares = cases[key]
    bad = [x for x in shares if x[0] < 0.97]
    badpdr = [x for x in bad if '-pdr-' in x[1] or 'latency' in x[1]]
    print(key, pdr, len(shares), round(min(x[0] for x in shares), 3), len(bad), len(badpdr))
