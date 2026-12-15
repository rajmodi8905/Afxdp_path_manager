#!/usr/bin/python3 -I
import json, re, sys
d = sys.argv[1]
for nic, side in (('enp193s0f0np0', 'rx'), ('enp129s0f0np0', 'tx'), ('enp129s0f1np1', 'rx')):
    a = json.load(open(d + '/raw/paper-nic-after.json'))['interfaces'][nic]['ethtool']['statistics']
    b = json.load(open(d + '/raw/paper-nic-before.json'))['interfaces'][nic]['ethtool']['statistics']
    out = {k: a[k] - b.get(k, 0) for k in sorted(a)
           if isinstance(a[k], int) and a[k] - b.get(k, 0) > 1000 and '_bytes' not in k
           and not re.match(r'(rx|tx)\d+_', k) and k.startswith(side)}
    print(' ', nic, side, out)
