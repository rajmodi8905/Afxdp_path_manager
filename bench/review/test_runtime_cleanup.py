import fcntl
import json
import multiprocessing
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from runtime_cleanup import clean_prefix, ensure_capacity, point_prefixes


def hold_lock(path, kind, connection):
    with open(path, 'r+') as file:
        if kind == 'flock':
            fcntl.flock(file, fcntl.LOCK_EX)
        else:
            fcntl.lockf(file, fcntl.LOCK_EX)
        connection.send('locked')
        connection.recv()


class RuntimeCleanupTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.base = Path(self.directory.name)
        self.runtime = self.base / 'runtime'
        self.runtime.mkdir()
        self.results = self.base / 'results'
        self.point = self.results / 'point'
        (self.point / 'raw').mkdir(parents=True)
        (self.point / 'metadata.json').write_text(json.dumps({'generator_command': ['gen', '--file-prefix', 'paper_gen_123']}))

    def prefix(self, name='paper_gen_123'):
        p = self.runtime / name
        p.mkdir()
        (p / 'config').write_text('runtime')
        return p

    def clean(self, prefix='paper_gen_123', active=None, apply=True):
        return clean_prefix(prefix, ['point/metadata.json'], self.runtime, set() if active is None else active, apply)

    def test_exact_metadata_and_log_provenance_only(self):
        (self.point / 'raw/app.log').write_text('EAL: Multi-process socket /var/run/dpdk/b1_dpdk_abc/mp_socket\n')
        p = point_prefixes(self.point, self.results)
        self.assertEqual({'paper_gen_123', 'b1_dpdk_abc'}, set(p))
        with self.assertRaises(ValueError):
            point_prefixes(self.base, self.results)
        with self.assertRaises(ValueError):
            self.clean(prefix='../other')
        with self.assertRaises(ValueError):
            self.clean(prefix='rte')

    def test_adapter_runtime_is_recognized_and_removed(self):
        (self.point / 'raw/manager.log').write_text('EAL: Multi-process socket /var/run/dpdk/p4_adapter_1604051/mp_socket\n')
        self.assertIn('p4_adapter_1604051', point_prefixes(self.point, self.results))
        path = self.prefix('p4_adapter_1604051')
        self.assertEqual('skipped-active', self.clean('p4_adapter_1604051', active={'p4_adapter_1604051'})['status'])
        self.assertTrue(path.exists())
        self.assertEqual('removed', self.clean('p4_adapter_1604051')['status'])
        self.assertFalse(path.exists())

    def test_startup_crash_prefix_requires_exact_benchmark_metadata(self):
        (self.point / 'metadata.json').write_text(json.dumps({'variant': 'dpdk_l2fwd', 'benchmark': 'b1-dpdk'}))
        self.assertEqual({'b1_dpdk_point_'}, set(point_prefixes(self.point, self.results)))
        (self.point / 'metadata.json').write_text(json.dumps({'variant': 'dpdk_l2fwd', 'benchmark': 'unrelated'}))
        self.assertEqual({}, point_prefixes(self.point, self.results))

    def test_capacity_check_prevents_startup_on_full_runtime_filesystem(self):
        usage = type('Usage', (), {'free': 0})()
        with patch('runtime_cleanup.shutil.disk_usage', return_value=usage):
            with self.assertRaisesRegex(RuntimeError, 'before starting a point'):
                ensure_capacity(self.runtime)
        self.assertGreater(ensure_capacity(self.runtime, minimum=1), 0)

    def test_both_kni_runtime_prefixes_require_exact_point_and_benchmark(self):
        (self.point / 'metadata.json').write_text(json.dumps({
            'variant': 'kni_physical_recirculation', 'benchmark': 'b4-kni-nic'}))
        (self.point / 'raw/app.log').write_text(
            'EAL: Multi-process socket /run/dpdk/stage14_native_other_/mp_socket\n')
        self.assertEqual({'stage14_native_point_', 'stage14_kni_point_'},
                         set(point_prefixes(self.point, self.results)))
        for prefix in ('stage14_native_point_', 'stage14_kni_point_'):
            p = self.prefix(prefix)
            self.assertEqual('removed', self.clean(prefix)['status'])
            self.assertFalse(p.exists())

    def test_unrelated_metadata_cannot_authorize_kni_runtime_state(self):
        (self.point / 'raw/app.log').write_text(
            'EAL: Multi-process socket /run/dpdk/stage14_kni_point_/mp_socket\n')
        self.assertEqual({'paper_gen_123'}, set(point_prefixes(self.point, self.results)))
        (self.point / 'metadata.json').write_text(json.dumps({
            'variant': 'kni_physical_recirculation', 'benchmark': 'unrelated'}))
        self.assertEqual({}, point_prefixes(self.point, self.results))

    def test_inactive_runtime_removed_without_touching_results_or_unproven_sibling(self):
        p = self.prefix()
        other = self.prefix('paper_gen_456')
        result = self.clean()
        self.assertEqual('removed', result['status'])
        self.assertFalse(p.exists())
        self.assertTrue(other.exists())
        self.assertTrue((self.point / 'metadata.json').exists())

    def test_dry_run_and_active_prefix_are_preserved(self):
        p = self.prefix()
        self.assertEqual('eligible', self.clean(apply=False)['status'])
        self.assertTrue(p.exists())
        self.assertEqual('skipped-active', self.clean(active={'paper_gen_123'})['status'])
        self.assertTrue(p.exists())

    def test_directory_and_child_symlinks_cannot_escape_scope(self):
        target = self.base / 'unrelated'
        target.mkdir()
        (target / 'important').write_text('keep')
        (self.runtime / 'paper_gen_123').symlink_to(target, target_is_directory=True)
        self.assertEqual('skipped-unsafe-directory', self.clean()['status'])
        (self.runtime / 'paper_gen_123').unlink()
        p = self.prefix()
        (p / 'link').symlink_to(target / 'important')
        self.assertEqual('skipped-unsafe-entry', self.clean()['status'])
        self.assertEqual('keep', (target / 'important').read_text())
        self.assertTrue((p / 'config').exists())

    def test_both_eal_lock_styles_prevent_deletion(self):
        p = self.prefix()
        for kind in ('flock', 'posix'):
            parent, child = multiprocessing.Pipe()
            worker = multiprocessing.Process(target=hold_lock, args=(p / 'config', kind, child))
            worker.start()
            try:
                self.assertEqual('locked', parent.recv())
                self.assertEqual('skipped-locked', self.clean()['status'])
                self.assertTrue((p / 'config').exists())
            finally:
                parent.send('release')
                worker.join(timeout=5)
                if worker.is_alive():
                    worker.terminate()
                    worker.join()
                parent.close()
                child.close()
        self.assertEqual('removed', self.clean()['status'])


if __name__ == '__main__':
    unittest.main()
