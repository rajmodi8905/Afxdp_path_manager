import copy
import json
from pathlib import Path
import unittest

from copy_audit import audit_records


class CopyMechanismAudit(unittest.TestCase):
    def setUp(self):
        fixture = json.loads((Path(__file__).with_name('fixtures') / 'copy64-counters.json').read_text())
        self.records = copy.deepcopy(fixture['records'])
        self.delivered = fixture['delivered_including_warmup']

    def errors(self):
        return audit_records(self.records, self.delivered, 64)[0]

    def test_historical_baseline_has_positive_copy_and_two_nf_coverage(self):
        self.assertEqual(self.errors(), [])

    def test_cannot_label_a_zero_copy_path_as_the_copy_comparator(self):
        self.records[0]['copy_rx_packets'] = 0
        self.records[0]['copy_tx_bytes'] = 0
        errors = self.errors()
        self.assertIn('copy audit: packet coverage copy_rx_packets', errors)
        self.assertIn('copy audit: byte coverage copy_tx_bytes', errors)

    def test_missing_nf_or_native_side_activity_fails(self):
        self.records = [r for r in self.records if r.get('onvm_nf') != 2]
        self.assertIn('copy audit: expected two real ONVM NF identities', self.errors())
        self.records[1]['native_nf_instances'] = 1
        self.assertIn('copy audit: two-NF isolated workload invariant failed', self.errors())

    def test_ownership_failures_and_missing_health_counters_fail(self):
        self.records[0]['duplicate_frame_returns'] = 1
        del self.records[0]['kernel_rx_invalid_descs']
        errors = self.errors()
        self.assertIn('copy audit: ownership duplicate_frame_returns', errors)
        self.assertIn('copy audit: ownership kernel_rx_invalid_descs', errors)


if __name__ == '__main__':
    unittest.main()
