"""The handover must reject corrupted, invalid or misidentified chain evidence."""
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'analysis'))
import chain_checkpoint as report


class ChainCheckpoint(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.base = Path(self.directory.name) / 'checkpoint'
        shutil.copytree(ROOT / 'results/chain-sweep-handover', self.base)
        self.state = json.loads((self.base / 'campaign-status.json').read_text())
        self.case = next(iter(self.state['cases'].values()))
        relative = self.case['pdr']['records'][0]
        self.record = next(p for p in self.state['points'] if p['relative'] == relative)
        self.point_path = self.base / relative / self.record['evidence_file']

    def save_state(self):
        (self.base / 'campaign-status.json').write_text(json.dumps(self.state))

    def test_published_handover_has_eleven_complete_cases(self):
        state, rows = report.summaries(self.base)
        self.assertEqual(len(state['cases']), 11)
        self.assertEqual(len(rows), 22)
        self.assertTrue(all('rx_mpps_median' in row for row in rows))
        self.assertTrue(all(not any('ci95' in key for key in row) for row in rows))

    def test_corrupted_point_is_rejected(self):
        self.point_path.write_text('{}')
        with self.assertRaisesRegex(ValueError, 'digest changed'):
            report.summaries(self.base)

    def test_selected_source_failure_is_rejected(self):
        self.record['classification'] = 'source_censored'
        self.save_state()
        with self.assertRaisesRegex(ValueError, 'censored/failed'):
            report.summaries(self.base)

    def test_wrong_nf_count_rejected_even_with_updated_digest(self):
        point = json.loads(self.point_path.read_text())
        point['nf_count'] = 9
        self.point_path.write_text(json.dumps(point))
        self.record['evidence_sha256'] = hashlib.sha256(self.point_path.read_bytes()).hexdigest()
        self.save_state()
        with self.assertRaisesRegex(ValueError, 'Wrong chain workload'):
            report.summaries(self.base)


if __name__ == '__main__':
    unittest.main()
