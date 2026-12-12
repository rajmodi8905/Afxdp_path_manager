#!/usr/bin/python3 -I
import json, re, sys
d = sys.argv[1]
A = json.load(open(d + '/raw/paper-nic-after.json'))['interfaces']; B = json.load(open(d + '/raw/paper-nic-before.json'))['interfaces']
for nic in sorted(A):
    a, b = A[nic]['ethtool']['statistics'], B[nic]['ethtool']['statistics']
    out = {k: a[k] - b.get(k, 0) for k in sorted(a) if isinstance(a[k], int) and a[k] - b.get(k, 0) > 500
           and '_bytes' not in k and not re.match(r'(rx|tx|ch)\d+_', k) and 'prio' not in k}
    print(nic, out)
