"""Check public launch modes and reject inconsistent final benchmark claims."""
import copy
import csv
import importlib.util
from pathlib import Path
import shlex
import subprocess
import unittest
ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('result_analysis', ROOT / 'analysis/results.py')
analysis = importlib.util.module_from_spec(spec)
spec.loader.exec_module(analysis)


class ReleaseTests(unittest.TestCase):

    def command(self, mode):
        output = subprocess.check_output([str(ROOT / 'scripts/run_manager.sh'), '--mode', mode, '--dry-run'], text=True)
        return shlex.split(output)

    def test_independent_mode_uses_both_ports_with_ipc_disabled(self):
        command = self.command('independent')
        self.assertIn('AFXDP_CROSSCHAIN_MODE=off', command)
        self.assertIn('-d', command)
        self.assertIn('-D', command)

    def test_ipc_modes_cross_after_the_full_source_chain(self):
        for mode in ('a2o', 'o2a', 'bidir'):
            command = self.command(mode)
            self.assertIn('AFXDP_CROSSCHAIN_MODE=' + mode, command)
            self.assertIn('AFXDP_A2O_AFTER_NATIVE=1', command)
            self.assertIn('AFXDP_A2O_TARGET_SERVICE=1', command)
            self.assertIn('AFXDP_O2A_AFTER_SERVICE=2', command)
            self.assertIn('AFXDP_O2A_TARGET_NATIVE=0', command)

    def test_standalone_variants_disable_the_unused_path(self):
        native = self.command('native-only')
        onvm = self.command('onvm-only')
        self.assertIn('--bench-native-only', native)
        self.assertNotIn('-D', native)
        self.assertIn('--bench-onvm-only', onvm)
        self.assertNotIn('-C', onvm)
        self.assertIn('AFXDP_CROSSCHAIN_MODE=off', native)
        self.assertIn('AFXDP_CROSSCHAIN_MODE=off', onvm)

    def test_rejected_mode_never_launches_the_manager(self):
        result = subprocess.run([str(ROOT / 'scripts/run_manager.sh'), '--mode', 'invalid', '--dry-run'], capture_output=True)
        self.assertEqual(result.returncode, 64)

    def test_results_keep_three_independent_runs_and_equal_paired_loads(self):
        with (ROOT / 'results/runs.csv').open() as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(analysis.summarize(rows)), 32)
        with self.assertRaises(ValueError):
            analysis.summarize(rows[:-1])
        changed = copy.deepcopy(rows)
        for row in changed:
            if row['variant'] == 'zero_copy_ipc_o2a' and row['frame_size'] == '64':
                row['requested_offered_pps'] = str(int(row['requested_offered_pps']) + 1)
        with self.assertRaises(ValueError):
            analysis.summarize(changed)

    def test_nonzero_loss_and_reordering_are_retained_but_integrity_errors_reject(self):
        with (ROOT / 'results/runs.csv').open() as stream:
            rows = list(csv.DictReader(stream))
        self.assertTrue(any((float(r['loss_pct']) > 0 for r in rows)))
        self.assertTrue(any((r['ordering_preserved'] == 'false' for r in rows)))
        changed = copy.deepcopy(rows)
        changed[0]['correctness_pass'] = 'false'
        with self.assertRaises(ValueError):
            analysis.summarize(changed)


if __name__ == '__main__':
    unittest.main()
