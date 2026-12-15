"""Control experiment E1: the copying crossing must really copy, and only when asked."""
from pathlib import Path
import os
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'bench/zerocopy'))
sys.path.insert(0, str(ROOT / 'bench/tests'))
from audit import audit_records
from test_zero_copy_benchmark import records


def copy_records():
    rows = records()
    rows[-1].update(handoff_mechanism='copy', handoff_zero_copy_packets=0,
                    handoff_copy_packets=12, handoff_copy_bytes=12 * 60,
                    benchmark_handoff_copy_packets=12, benchmark_handoff_copy_bytes=12 * 60)
    return rows


class CopyCrossingAuditTests(unittest.TestCase):
    def test_copying_run_passes_only_in_copy_mode(self):
        with mock.patch.dict(os.environ, {'BENCH_CROSSING_COPY': '1'}):
            errors, evidence = audit_records(copy_records(), 'zero_copy_ipc_o2a', 10)
        self.assertEqual(errors, [])
        self.assertEqual(evidence['crossing_handoff'], 'copy')
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('BENCH_CROSSING_COPY', None)
            errors, _ = audit_records(copy_records(), 'zero_copy_ipc_o2a', 10)
        self.assertIn('zero-copy audit: IPC handoff_mechanism', errors)

    def test_copy_mode_rejects_a_zero_copy_manager(self):
        with mock.patch.dict(os.environ, {'BENCH_CROSSING_COPY': '1'}):
            errors, _ = audit_records(records(), 'zero_copy_ipc_o2a', 10)
        self.assertIn('zero-copy audit: IPC handoff_mechanism', errors)
        self.assertIn('zero-copy audit: copying-crossing coverage', errors)

    def test_copy_mode_requires_every_handoff_copied(self):
        rows = copy_records()
        rows[-1]['benchmark_handoff_copy_packets'] = 11
        with mock.patch.dict(os.environ, {'BENCH_CROSSING_COPY': '1'}):
            errors, _ = audit_records(rows, 'zero_copy_ipc_o2a', 10)
        self.assertIn('zero-copy audit: copying-crossing coverage', errors)

    def test_copy_mode_is_refused_without_a_crossing(self):
        rows = [r for r in records() if not r.get('crosschain_ready') and not r.get('frame_audit')]
        with mock.patch.dict(os.environ, {'BENCH_CROSSING_COPY': '1'}):
            errors, _ = audit_records(rows, 'combined_manager_native_only', 10)
        self.assertIn('zero-copy audit: copying crossing requested for a variant without a crossing', errors)


if __name__ == '__main__':
    unittest.main()
