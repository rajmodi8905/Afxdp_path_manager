import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from report_copy_profiles import function_identity, parse_table, verify_group


class SampleAccounting(unittest.TestCase):
    def test_retains_known_and_unresolved_samples(self):
        table = '# Total Lost Samples: 0\n1000;10;manager;manager;[.] combined_dpdk_rx\n200;2;manager;[unknown];[.] 0xdead\n'
        rows = parse_table(table)
        self.assertEqual(sum(row['period'] for row in rows), 1200)
        self.assertEqual(sum(row['samples'] for row in rows), 12)
        self.assertEqual(function_identity(rows[1])[-1], '[unresolved]')
        changed = dict(rows[1], symbol='[.] 0xbeef')
        self.assertEqual(function_identity(rows[1]), function_identity(changed))

    def test_lost_or_unaccounted_profiles_never_pass(self):
        for text in ('# Total Lost Samples: 1\n100;1;comm;dso;symbol\n',
                     '100;1;comm;dso;symbol\n', '# Total Lost Samples: 0\n',
                     '# Total Lost Samples: 0\n100;0;comm;dso;symbol\n'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_table(text)


class InstrumentationSeparation(unittest.TestCase):
    def test_instrumented_point_cannot_be_selected_as_uninstrumented(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            members, records = [], {}
            for rep in range(1, 6):
                relative = f'points/copy/{rep}'
                path = base / relative / 'point.json'
                path.parent.mkdir(parents=True)
                point = {'duration_seconds': 30, 'offered_packets': 30000000,
                         'received_packets': 30000000, 'loss_pct': 0, 'repetition': rep,
                         'correctness_pass': True, 'generator_rate_pass': True, 'cleanup_verified': True,
                         'frame_size': 64, 'nf_count': 2, 'variant': 'combined_manager_onvm_only',
                         'dut_queues': 1, 'generator_queues': 11, 'traffic_flows': 56,
                         'instrumented_profile_run': False, 'offered_mpps': 1, 'rx_mpps': 1}
                path.write_text(json.dumps(point))
                records[relative] = {'identity': ['copy', 64, 1000000, 'final', rep, None],
                                     'classification': 'valid', 'returncode': 0, 'evidence_file': 'point.json',
                                     'evidence_sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
                members.append(relative)
            self.assertEqual(len(verify_group(base, members, records, 'copy', 64, 1000000, None)), 5)
            path = base / members[0] / 'point.json'
            point = json.loads(path.read_text())
            point['instrumented_profile_run'] = True
            path.write_text(json.dumps(point))
            records[members[0]]['evidence_sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
            with self.assertRaisesRegex(ValueError, 'Profiled data cannot enter'):
                verify_group(base, members, records, 'copy', 64, 1000000, None)


if __name__ == '__main__':
    unittest.main()
