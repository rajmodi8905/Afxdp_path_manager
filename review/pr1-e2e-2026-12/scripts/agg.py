#!/usr/bin/python3 -I
import collections, re, sys
c = collections.Counter(); n = 0
for line in open(sys.argv[1]):
    m = re.search(r'pr1e2e/?(\w*)?.*?d=0x([0-9a-f]+) s=0x([0-9a-f]+)', line) or re.search(r'(mp|sq): .*d=0x([0-9a-f]+) s=0x([0-9a-f]+)', line)
    if not m: continue
    d, s = int(m.group(2), 16), int(m.group(3), 16)
    mac = lambda v: ':'.join(f'{(v >> (8*i)) & 0xff:02x}' for i in range(6))
    c[(mac(d), mac(s))] += 1; n += 1
print('samples', n)
for (d, s), k in c.most_common(8): print(f'  dst={d} src={s} {k} ({k/n:.1%})')
print('  distinct dst', len({d for d, _ in c}), 'distinct src', len({s for _, s in c}))
