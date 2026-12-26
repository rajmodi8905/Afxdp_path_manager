import copy
from pathlib import Path
import tempfile
import unittest

from matched_baseline_audit import audit_records


class MatchedBaselineAuditTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.raw = Path(self.directory.name)
        self.port = {'baseline_port_configuration': True, 'port': 0, 'driver': 'net_af_xdp',
                     'rx_queues': 1, 'tx_queues': 1}
        self.descriptors = {'baseline_descriptor_configuration': True, 'port': 0,
                            'rx_descriptors': 8192, 'tx_descriptors': 8192}
        self.socket = {'af_xdp_pmd_socket': True, 'fd': 14, 'options_supported': True,
                       'zero_copy': True, 'statistics_supported': True,
                       'rx_invalid_descs': 0, 'tx_invalid_descs': 0, 'rx_dropped': 7}
        self.records = [self.port, self.descriptors,
                        dict(self.socket, phase='created'), dict(self.socket, phase='before-delete')]

    def stages(self, count):
        for number in range(1, count + 1):
            mode, destination = ('out', 0) if number == count else ('next', number + 1)
            (self.raw / f'nf{number}.log').write_text(
                f'AMMA_NF_FINAL mode={mode} destination={destination} packets=101 benchmark_packets=100 hop_failures=0\n')

    def errors(self, records=None, count=2, af_xdp=True):
        return audit_records(self.records if records is None else records, self.raw, count, 100, af_xdp)[0]

    def test_all_supported_chain_lengths_have_real_stage_coverage(self):
        for count in (1, 2, 3, 4):
            with self.subTest(count=count):
                self.stages(count)
                self.assertEqual([], self.errors(count=count))
        with self.assertRaises(ValueError):
            self.errors(count=5)

    def test_missing_incorrect_or_duplicated_nf_evidence_fails(self):
        self.stages(2)
        path = self.raw / 'nf1.log'
        original = path.read_text()
        for replacement in ('', original * 2, original.replace('next destination=2', 'out destination=0'),
                            original.replace('benchmark_packets=100', 'benchmark_packets=99'),
                            original.replace('hop_failures=0', 'hop_failures=1')):
            with self.subTest(replacement=replacement):
                path.write_text(replacement)
                self.assertTrue(self.errors())

    def test_single_queue_driver_and_initial_fill_coverage_required(self):
        self.stages(2)
        for index, key, value in ((0, 'rx_queues', 2), (0, 'tx_queues', 4), (0, 'driver', 'net_null'),
                                  (0, 'port', 1), (1, 'rx_descriptors', 1024), (1, 'tx_descriptors', 0)):
            records = copy.deepcopy(self.records)
            records[index][key] = value
            self.assertTrue(self.errors(records))
        self.assertTrue(self.errors(self.records + [self.descriptors]))

    def test_same_healthy_zero_copy_socket_must_survive_to_teardown(self):
        self.stages(2)
        for key, value in (('fd', 15), ('options_supported', False), ('zero_copy', False),
                           ('statistics_supported', False), ('rx_invalid_descs', 1), ('tx_invalid_descs', 1)):
            records = copy.deepcopy(self.records)
            records[-1][key] = value
            self.assertTrue(self.errors(records))
        self.assertTrue(self.errors(self.records[:-1]))
        self.assertTrue(self.errors(self.records + [self.records[-1]]))

    def test_physical_pmd_must_not_create_xsk(self):
        self.stages(2)
        physical = [dict(self.port, driver='net_mlx5'), self.descriptors]
        self.assertEqual([], self.errors(physical, af_xdp=False))
        self.assertTrue(self.errors(physical + self.records[2:], af_xdp=False))


if __name__ == '__main__':
    unittest.main()
