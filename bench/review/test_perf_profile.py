import unittest
from pathlib import Path
import signal
import tempfile
from unittest.mock import Mock, patch

import perf_profile as M


class ProfileProtocol(unittest.TestCase):
    def test_rejects_truncated_or_error_ack(self):
        for reply in (b'ack\n', b'ack\0', b'ack\n\0'):
            self.assertTrue(M.acknowledged(reply))
        for reply in (b'', b'error\n', b'acknowledged\n', b'ac', b'ack'):
            self.assertFalse(M.acknowledged(reply))

    def test_control_interval_and_own_process_cleanup(self):
        child = Mock()
        child.poll.side_effect = [None, 0]
        child.wait.return_value = 0
        with tempfile.TemporaryDirectory() as directory, patch.object(M.subprocess, 'Popen', return_value=child):
            profile = M.Profile('cycles', '24-31', Path(directory) / 'profile')
            with self.assertRaisesRegex(RuntimeError, 'completed measurement interval'):
                profile.metadata()
            with patch.object(M.os, 'write') as write, patch.object(M.os, 'read', return_value=b'ack\n'), \
                    patch.object(M.select, 'select', return_value=([profile.read_ack], [], [])), \
                    patch.object(M.time, 'monotonic_ns', side_effect=[1000000000, 31000000000]):
                profile.control('enable')
                profile.control('disable')
                self.assertEqual([call.args[1] for call in write.call_args_list], [b'enable\n', b'disable\n'])
            self.assertEqual(profile.metadata()['duration_seconds'], 30)
            profile.stop()
            child.send_signal.assert_called_once_with(signal.SIGINT)
            self.assertIsNone(profile.read_ctl)
            self.assertIsNone(profile.write_ack)
            self.assertTrue(profile.log.closed)

    def test_failed_profiler_never_becomes_valid_and_closes_descriptors(self):
        child = Mock()
        child.poll.return_value = 1
        child.wait.return_value = 1
        with tempfile.TemporaryDirectory() as directory, patch.object(M.subprocess, 'Popen', return_value=child):
            profile = M.Profile('cache-misses', '24-31', Path(directory) / 'profile')
            with self.assertRaisesRegex(RuntimeError, 'failed with status 1'):
                profile.stop()
            self.assertIsNone(profile.read_ack)
            self.assertTrue(profile.log.closed)


if __name__ == '__main__':
    unittest.main()
