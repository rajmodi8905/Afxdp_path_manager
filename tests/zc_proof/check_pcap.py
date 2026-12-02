#!/usr/bin/env python3
"""Wire check: packets captured on a generator came out of the DUT with the
in-place stamp written at RX, and (for NF routes) the NF's in-place marker.
usage: check_pcap.py <pcap> <gen_port> <mode>"""
import struct, sys

path, port, mode = sys.argv[1], int(sys.argv[2]), sys.argv[3]
MAGIC = 0x5A43
data = open(path, 'rb').read()
le = data[:4] == b'\xd4\xc3\xb2\xa1'
E = '<' if le else '>'
off, n, stamped, marked, unmarked, bad, other = 24, 0, 0, 0, 0, 0, 0
TEST_DST = {bytes([198, 18, 0, 1]), bytes([198, 18, 1, 1])}
frames = set()
while off + 16 <= len(data):
    _, _, incl, _ = struct.unpack(E + 'IIII', data[off:off + 16])
    pkt = data[off + 16: off + 16 + incl]
    off += 16 + incl
    if len(pkt) < 58 or pkt[12:14] != b'\x08\x00' or pkt[23] != 17:
        continue
    if pkt[30:34] not in TEST_DST or pkt[36:38] != b'\x00\x09':
        other += 1  # not the pktgen test flow (e.g. a packet sent by the DUT's own kernel stack)
        continue
    n += 1
    magic, frame, seq = struct.unpack('<III', pkt[42:54])
    if magic != MAGIC:
        bad += 1
        continue
    stamped += 1
    frames.add(frame)
    mark = struct.unpack('<I', pkt[54:58])[0]
    if mark == (~frame ^ 0x00C0FFEE) & 0xFFFFFFFF:
        marked += 1
    else:
        unmarked += 1
# Which captured packets should carry the NF marker?
nf_expected = {('xfwd', 0): False, ('xfwd', 1): False, ('off', 0): False, ('off', 1): True,
               ('a2o', 1): True, ('o2a', 0): None, ('o2a', 1): True, ('bidir', 0): True, ('bidir', 1): True}
exp = nf_expected.get((mode, port))
# (mode, port) pairs where no test packet should come back on that generator
none_expected = {('a2o', 0), ('o2a', 1)}
if (mode, port) in none_expected:
    ok = n == 0
    print(f"  {'ok  ' if ok else 'FAIL'} wire check gen{port} ({mode}): {n} test packets (none expected), {other} non-test")
    sys.exit(0 if ok else 1)
ok = n > 0 and bad == 0 and (exp is None or (exp and unmarked == 0) or (exp is False and marked == 0))
slices = sorted({'A' if f < 32768 else 'B' for f in frames})
print(f"  {'ok  ' if ok else 'FAIL'} wire check gen{port} ({mode}): {n} captured UDP packets, {stamped} carry the DUT's "
      f"in-place RX stamp, {marked} carry the NF's in-place marker, {unmarked} without marker, {bad} unstamped; "
      f"{len(frames)} distinct UMEM frames (slices {','.join(slices)}); {other} non-test packets ignored")
sys.exit(0 if ok else 1)
