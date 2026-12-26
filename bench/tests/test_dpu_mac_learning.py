import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'bench/common'))
sys.path.insert(0, str(ROOT / 'bench/capacity'))
import dpu_mac_learning as learning
import capacity_support


class FakeSocket:
    def __init__(self, log):
        self.log = log
    def __enter__(self):
        return self
    def __exit__(self, *exc):
        return False
    def bind(self, address):
        self.log.append(('bind', address))
    def send(self, frame):
        self.log.append(('send', frame))


class DpuMacLearningTest(unittest.TestCase):
    def test_flow_macs_match_the_generator_steering(self):
        base = '08:c0:eb:bf:ef:fa'
        for f in range(learning.FLOWS):
            self.assertEqual(learning.flow_mac(base, f), capacity_support.flow_mac(base, f))

    def test_frames_carry_flow_sources_to_the_cabled_dut_port(self):
        frames = list(learning.frames('08:c0:eb:bf:ef:fa', '08:c0:eb:bf:ef:ca'))
        self.assertEqual(len(frames), 56)
        for f, frame in enumerate(frames):
            self.assertEqual(len(frame), 60)
            self.assertEqual(frame[:6], bytes.fromhex('08c0ebbfefca'))
            self.assertEqual(frame[6:12], bytes([0x0a, 0xc0, 0xeb, 0xbf, 0xc0, f]))
            self.assertEqual(frame[12:14], b'\x88\xb6')  # never the benchmark ethertype

    def test_announce_sends_from_both_generator_ports(self):
        config = dict(GEN_AF_XDP='g0', GEN_DPDK='g1', DUT_AF_XDP='d0', DUT_DPDK='d1')
        macs = dict(g0='08:c0:eb:bf:ef:fa', g1='08:c0:eb:bf:ef:fb',
                    d0='08:c0:eb:bf:ef:ca', d1='08:c0:eb:bf:ef:cb')
        log, original = [], learning.address
        learning.address = lambda interface: macs[interface]
        try:
            with tempfile.TemporaryDirectory() as directory:
                record = Path(directory) / 'learning.json'
                evidence = learning.announce(config, record, opener=lambda: FakeSocket(log),
                                             clock=lambda seconds: None)
                self.assertEqual(json.loads(record.read_text()), evidence)
        finally:
            learning.address = original
        self.assertEqual([entry for entry in log if entry[0] == 'bind'],
                         [('bind', ('g0', 0)), ('bind', ('g1', 0)), ('bind', ('d0', 0)), ('bind', ('d1', 0))])
        sends = [entry[1] for entry in log if entry[0] == 'send']
        self.assertEqual(len(sends), 2 * learning.ROUNDS * learning.FLOWS + 2 * learning.ROUNDS)
        dut = sends[2 * learning.ROUNDS * learning.FLOWS:]
        self.assertTrue(all(f[6:12] == bytes.fromhex('08c0ebbfefca') for f in dut[:learning.ROUNDS]))
        self.assertTrue(all(f[:6] == bytes.fromhex('08c0ebbfeffa') for f in dut[:learning.ROUNDS]))
        self.assertTrue(all(frame[:6] == bytes.fromhex('08c0ebbfefca') for frame in sends[:168]))
        self.assertTrue(all(frame[:6] == bytes.fromhex('08c0ebbfefcb') for frame in sends[168:336]))
        self.assertEqual(evidence['sent']['g0']['frames'], 168)
        self.assertEqual(evidence['sent']['d1']['source'], '08:c0:eb:bf:ef:cb')


if __name__ == '__main__':
    unittest.main()
