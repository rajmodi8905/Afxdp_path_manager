"""Teach the testbed's BlueField-2 e-switches where the benchmark flow MACs live.

amma's NICs are BlueField-2 DPUs in embedded (DPU) mode: every frame crosses an
Open vSwitch bridge on the card's ARM cores, which forwards by learned MAC.
Learned entries age out after about 300 s. When a flow's destination MAC is not
learned on the receiving port's bridge, OVS floods it through the ARM software
path, which sustains only about 0.19 Mpps. That happens for any path whose
return traffic leaves on a different port than the generator transmits from
(the native-to-ONVM crossing), so the generator, not the DUT, capped it.

Before each point, while no DUT program is attached, send a few frames from
each generator port whose source MACs are the 56 flow MACs. Both DPUs then
learn the flow MACs on the correct side. The frames use the IEEE local
experimental ethertype 0x88b6 (benchmark traffic uses 0x88b5), are addressed
to the cabled DUT port, and are dropped by the DUT's kernel.
"""
import json
import socket
import time
from pathlib import Path

FLOWS = 56
LEARN_ETHERTYPE = 0x88B6
ROUNDS = 3
PAIRS = (('GEN_AF_XDP', 'DUT_AF_XDP'), ('GEN_DPDK', 'DUT_DPDK'))


def flow_mac(base, index):
    values = [int(x, 16) for x in base.split(':')]
    values[0] |= 2
    values[4] = 0xC0
    values[5] = index
    return ':'.join(f'{v:02x}' for v in values)


def mac_bytes(text):
    return bytes.fromhex(text.replace(':', ''))


def frames(base, destination, flows=FLOWS):
    payload = b'afxdp-bench-mac-learning'.ljust(46, b'\0')
    for f in range(flows):
        yield (mac_bytes(destination) + mac_bytes(flow_mac(base, f)) +
               LEARN_ETHERTYPE.to_bytes(2, 'big') + payload)


def address(interface):
    return Path(f'/sys/class/net/{interface}/address').read_text().strip()


def announce(config, record=None, opener=None, clock=time.sleep):
    """Send ROUNDS x FLOWS learning frames from each generator port."""
    opener = opener or (lambda: socket.socket(socket.AF_PACKET, socket.SOCK_RAW))
    base = address(config['GEN_AF_XDP'])
    sent = {}
    for generator, dut in PAIRS:
        interface, destination = config[generator], address(config[dut])
        with opener() as sock:
            sock.bind((interface, 0))
            count = 0
            for _ in range(ROUNDS):
                for frame in frames(base, destination):
                    sock.send(frame)
                    count += 1
                clock(0.02)
        sent[interface] = dict(frames=count, destination=destination)
    # The DUT-side DPUs must also know the DUT host MACs: a path that only
    # receives on a DUT port never transmits that port's own address.
    for generator, dut in PAIRS:
        interface, own = config[dut], address(config[dut])
        frame = (mac_bytes(address(config[generator])) + mac_bytes(own) +
                 LEARN_ETHERTYPE.to_bytes(2, 'big') + b'afxdp-bench-mac-learning'.ljust(46, b'\0'))
        with opener() as sock:
            sock.bind((interface, 0))
            for _ in range(ROUNDS):
                sock.send(frame)
        sent[interface] = dict(frames=ROUNDS, source=own)
    # Let both DPUs' OVS revalidators install the learned entries.
    clock(0.2)
    evidence = dict(reason='BlueField-2 OVS MAC learning before DUT start',
                    flow_mac_base=base, flows=FLOWS, rounds=ROUNDS,
                    ethertype=f'0x{LEARN_ETHERTYPE:04x}', sent=sent)
    if record is not None:
        record.write_text(json.dumps(evidence, indent=2, sort_keys=True) + '\n')
    return evidence
