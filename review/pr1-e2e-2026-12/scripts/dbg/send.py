#!/usr/bin/python3 -I
"""Send N 64-byte UDP frames out IFACE to DST_MAC at about RATE pps (raw socket, root)."""
import socket, struct, sys, time
iface, dst, n, rate = sys.argv[1], bytes.fromhex(sys.argv[2].replace(':', '')), int(sys.argv[3]), float(sys.argv[4])
nflows = int(sys.argv[5]) if len(sys.argv) > 5 else 1
src = open(f'/sys/class/net/{iface}/address').read().strip()
src = bytes.fromhex(src.replace(':', ''))
s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW)
s.bind((iface, 0))
def frame(i):
    ip = struct.pack('!BBHHHBBH4s4s', 0x45, 0, 46, 0, 0, 64, 17, 0, bytes([10, 0, 0, 1]), bytes([10, 0, 1, i % 250 + 1]))
    udp = struct.pack('!HHHH', 1024 + i, 2048, 26, 0)
    return dst + src + b'\x08\x00' + ip + udp + bytes(18)
frames = [frame(i) for i in range(nflows)]
start = time.perf_counter(); sent = 0
while sent < n:
    s.send(frames[sent % nflows]); sent += 1
    if sent % 64 == 0:
        ahead = sent / rate - (time.perf_counter() - start)
        if ahead > 0: time.sleep(ahead)
print(f'sent {sent} in {time.perf_counter()-start:.2f}s')
