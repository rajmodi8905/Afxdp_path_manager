import importlib.util
from pathlib import Path
import unittest
import hashlib
import json
import tempfile

S = importlib.util.spec_from_file_location('report', Path(__file__).resolve().parents[1] / 'analysis/review_ndrpdr.py')
M = importlib.util.module_from_spec(S)
S.loader.exec_module(M)


class Summaries(unittest.TestCase):
    def test_constant_runs_have_zero_width_interval(self):
        self.assertEqual(M.interval([12.0] * 5, samples=100), (12.0, 12.0, 12.0))

    def test_bootstrap_is_reproducible_and_bounds_median(self):
        values = [1., 2., 3., 4., 9.]
        first = M.interval(values, samples=500)
        self.assertEqual(first, M.interval(values, samples=500))
        self.assertLessEqual(first[1], first[0])
        self.assertGreaterEqual(first[2], first[0])
        self.assertEqual(first[0], 3)

    def test_does_not_silently_accept_incomplete_groups(self):
        with self.assertRaises(ValueError):
            M.interval([1., 2., 3.])
        with self.assertRaises(ValueError):
            M.interval([1., 2., float('nan'), 4., 5.])

class OfflineGuard(unittest.TestCase):
    def test_rejects_plotting_while_hardware_lock_is_owned(self):
        import tempfile
        import fcntl
        with tempfile.NamedTemporaryFile() as file:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(RuntimeError):
                with M.offline_analysis(True, file.name):
                    self.fail('guard should reject')

    def test_requires_a_lock_for_cdf_export(self):
        with self.assertRaises(ValueError):
            with M.offline_analysis(True, None):
                pass


class SelectedEvidence(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.base = Path(self.directory.name)
        self.relative = 'points/example/64/one'
        self.path = self.base / self.relative / 'point.json'
        self.path.parent.mkdir(parents=True)
        self.point = dict(correctness_pass=True, generator_rate_pass=True,
                          cleanup_verified=True, duration_seconds=30,
                          offered_packets=10000, received_packets=9995,
                          loss_pct=0.05, repetition=1,
                          variant='example', frame_size=64)
        self.record = dict(evidence_file='point.json', classification='valid',
                           returncode=0, identity=['example', 64, 10000])
        self.records = {self.relative: self.record}
        self.write()

    def write(self):
        self.path.write_text(json.dumps(self.point))
        self.record['evidence_sha256'] = hashlib.sha256(self.path.read_bytes()).hexdigest()

    def test_valid_point_and_later_evidence_mutation(self):
        self.assertEqual(M.verified_point(self.base, self.relative, self.records), self.point)
        self.path.write_text('{}')
        with self.assertRaisesRegex(ValueError, 'digest differs'):
            M.verified_point(self.base, self.relative, self.records)

    def test_failed_or_censored_evidence_cannot_be_selected(self):
        for classification in ('source_censored', 'acquisition_failed'):
            self.record['classification'] = classification
            with self.assertRaisesRegex(ValueError, 'censored/failed'):
                M.verified_point(self.base, self.relative, self.records)

    def test_counts_loss_and_cleanup_are_independent_gates(self):
        original = dict(self.point)
        for changes in (dict(received_packets=10001), dict(loss_pct=0),
                        dict(cleanup_verified=False), dict(duration_seconds=5)):
            self.point = dict(original, **changes)
            self.write()
            with self.assertRaises(ValueError):
                M.verified_point(self.base, self.relative, self.records)

    def test_repeated_path_cannot_count_as_five_independent_runs(self):
        with self.assertRaisesRegex(ValueError, 'five independent'):
            M.verify_group(self.base, [self.relative] * 5, self.records,
                           'example', 64, 0.1)


if __name__ == '__main__':
    unittest.main()
