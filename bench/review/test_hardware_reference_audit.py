"""Check that reference socket evidence is distinct from XPM ownership records."""
import importlib.util
from pathlib import Path
import unittest

path = Path(__file__).resolve().parents[1] / 'baselines/hardware_reference/audit.py'
spec = importlib.util.spec_from_file_location('reference_audit', path)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


class ReferenceSocketAuditTests(unittest.TestCase):
    def test_xdpsock_requires_actual_zero_copy_on_expected_queue(self):
        text = 'UNCONN 0 0 eth0:q0 * ino:123\n\tumem(id:0,zc:1,refs:1)\n'
        self.assertTrue(audit.verify('xdpsock', text, ['eth0'])['passed'])
        self.assertFalse(audit.verify('xdpsock', text.replace('zc:1', 'zc:0'), ['eth0'])['passed'])
        self.assertFalse(audit.verify('xdpsock', text, ['eth1'])['passed'])

    def test_modern_requires_both_sockets_and_shared_umem(self):
        first = 'XPM_AF_XDP_SOCKET iface=eth0 queue=0 fd=10 zc=1 shared=0 options_ok=1\n'
        second = 'XPM_AF_XDP_SOCKET iface=eth1 queue=0 fd=11 zc=1 shared=1 options_ok=1\n'
        self.assertTrue(audit.verify('modern', first + second, ['eth0', 'eth1'])['passed'])
        self.assertFalse(audit.verify('modern', first, ['eth0', 'eth1'])['passed'])
        self.assertFalse(audit.verify('modern', first + second.replace('shared=1', 'shared=0'), ['eth0', 'eth1'])['passed'])
        self.assertFalse(audit.verify('modern', first + second.replace('zc=1', 'zc=0'), ['eth0', 'eth1'])['passed'])

    def test_one_modern_port_needs_zero_copy_but_no_sharing(self):
        text = 'XPM_AF_XDP_SOCKET iface=eth0 queue=0 fd=10 zc=1 shared=0 options_ok=1\n'
        self.assertTrue(audit.verify('modern', text, ['eth0'])['passed'])
        self.assertFalse(audit.verify('modern', text.replace('zc=1', 'zc=0'), ['eth0'])['passed'])


if __name__ == '__main__':
    unittest.main()
