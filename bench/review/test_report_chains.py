import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from chain_plan import plan
from report_chains import verified_group


class ChainEvidence(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.base = Path(self.directory.name)
        self.plan = plan('onvm', 4)
        self.records = {}
        self.members = []
        for rep in range(1, 6):
            relative = f'points/onvm/4/64/run-{rep}'
            folder = self.base / relative
            folder.mkdir(parents=True)
            point = {'duration_seconds': 30, 'offered_packets': 3000000,
                     'received_packets': 3000000, 'loss_pct': 0, 'repetition': rep,
                     'nf_count': 4, 'variant': self.plan['variant'], 'frame_size': 64,
                     'correctness_pass': True, 'generator_rate_pass': True,
                     'cleanup_verified': True}
            (folder / 'point.json').write_text(json.dumps(point))
            self.records[relative] = {
                'classification': 'valid', 'returncode': 0, 'evidence_file': 'point.json',
                'evidence_sha256': hashlib.sha256((folder / 'point.json').read_bytes()).hexdigest(),
                'identity': ['onvm', 4, self.plan['variant'], 64, 100000, 30, 'pdr', rep],
            }
            self.members.append(relative)

    def verify(self):
        return verified_group(self.base, self.members, self.records, self.plan, 64, 100000, .1)

    def replace_point(self, update, refresh_digest=True):
        relative = self.members[0]
        path = self.base / relative / 'point.json'
        point = json.loads(path.read_text())
        point.update(update)
        path.write_text(json.dumps(point))
        if refresh_digest:
            self.records[relative]['evidence_sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()

    def test_valid_group_and_shortened_chain_rejected(self):
        self.assertEqual(len(self.verify()), 5)
        self.replace_point({'nf_count': 3})
        with self.assertRaisesRegex(ValueError, 'Chain workload mismatch'):
            self.verify()

    def test_packet_loss_cannot_be_hidden_as_pdr(self):
        self.replace_point({'received_packets': 2994000, 'loss_pct': .2})
        with self.assertRaisesRegex(ValueError, 'exceeds threshold'):
            self.verify()

    def test_digest_and_requested_rate_are_verified(self):
        self.replace_point({'nf_count': 3}, refresh_digest=False)
        with self.assertRaisesRegex(ValueError, 'digest differs'):
            self.verify()
        self.replace_point({'nf_count': 4})
        self.records[self.members[0]]['identity'][4] = 200000
        with self.assertRaisesRegex(ValueError, 'identity mismatch'):
            self.verify()


if __name__ == '__main__':
    unittest.main()
