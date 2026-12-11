"""Regressions for an exiting process disappearing during teardown."""

import importlib.util
import os
from pathlib import Path
import unittest
from unittest.mock import patch

HARNESS = Path(os.environ.get('REVIEW_MEASUREMENT_HARNESS',
                              Path(__file__).resolve().parents[1] / 'paper/measure_point.py'))
SPEC = importlib.util.spec_from_file_location('measurement_cleanup', HARNESS)
M = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(M)


class ProcessDisappearance(unittest.TestCase):
    def test_proc_read_handles_both_disappearance_errnos(self):
        for error in (FileNotFoundError, ProcessLookupError):
            with self.subTest(error=error), patch.object(M.Path, 'read_text', side_effect=error):
                self.assertIsNone(M.proc_stat(123))

    def test_does_not_hide_permission_or_io_failure(self):
        for error in (PermissionError, OSError):
            with self.subTest(error=error), patch.object(M.Path, 'read_text', side_effect=error):
                with self.assertRaises(error):
                    M.proc_stat(123)

    def test_exit_between_identity_check_and_signal_is_benign(self):
        with patch.object(M, 'proc_stat', return_value={'state': 'S', 'start': '42'}), \
                patch.object(M.os, 'kill', side_effect=ProcessLookupError) as kill:
            M.stop_owned(123, {'123': '42'})
            kill.assert_called_once_with(123, M.signal.SIGINT)

    def test_unowned_or_reused_pid_is_never_signalled(self):
        with patch.object(M, 'proc_stat', return_value={'state': 'S', 'start': '43'}), \
                patch.object(M.os, 'kill') as kill:
            with self.assertRaisesRegex(RuntimeError, 'unowned PID'):
                M.stop_owned(123, {'123': '42'})
            kill.assert_not_called()

    def test_observed_nonzero_exit_still_fails(self):
        with patch.object(M, 'proc_stat', return_value={'state': 'Z', 'start': '42', 'exit_code': 256}):
            with self.assertRaisesRegex(RuntimeError, 'exited with status'):
                M.stop_owned(123, {'123': '42'})


if __name__ == '__main__':
    unittest.main()
