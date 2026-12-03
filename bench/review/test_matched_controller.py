from collections import Counter
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from matched_baselines import (expected_executables, point_environment, related_files,
                               validate_executables, validate_resources, verify_related)
from matched_plan import all_plans, plan
from report_matched_baselines import audit_point, validated_qualifications
import ndrpdr as ndr


class MatchedExecutionTests(unittest.TestCase):
    def test_full_matrix_is_four_kinds_by_four_lengths_and_two_sizes(self):
        plans = all_plans()
        self.assertEqual(16, len(plans))
        self.assertEqual(16, len({(p['kind'], p['length']) for p in plans}))
        self.assertTrue(all(1 <= p['length'] <= 4 for p in plans))
        for p in plans:
            with patch.dict(os.environ, {'BENCH_REQUIRE_COPY_AUDIT': '1', 'AFXDP_PORT1_RX_CORE': '0'}):
                env = point_environment(p, Path('/inputs'), Path('/impl'), Path('/baseline'))
            self.assertEqual('28', env['BENCH_PORT1_RX_CORE'])
            self.assertEqual('25', env['BENCH_PORT1_TX_CORE'])
            self.assertEqual('24', env['BENCH_MANAGER_CORE'])
            self.assertEqual('29', env['BENCH_DUT_IRQ_CPU'])
            self.assertNotIn('BENCH_REQUIRE_COPY_AUDIT', env)
            self.assertNotIn('AFXDP_PORT1_RX_CORE', env)
            self.assertEqual(p['kind'] in ('native', 'onvm'), 'BENCH_REQUIRE_ZERO_COPY_AUDIT' in env)

    def test_actual_binary_multiplicity_and_digests_are_checked(self):
        for p in all_plans():
            expected = expected_executables(p, Path('/inputs'), Path('/impl'), Path('/baseline'))
            self.assertEqual(1 if p['kind'] == 'native' else p['length'] + 1, sum(expected.values()))
            hashes = {name: 'sha' for name in expected}
            metadata = {'implementation_git_sha': 'revision', 'running_dut_executables':
                        [{'path': name, 'sha256': 'sha'} for name in expected.elements()]}
            validate_executables(metadata, expected, hashes, 'revision')
            broken = copy.deepcopy(metadata)
            broken['running_dut_executables'].append(broken['running_dut_executables'][0])
            with self.assertRaisesRegex(RuntimeError, 'number of NF processes'):
                validate_executables(broken, expected, hashes, 'revision')
            broken = copy.deepcopy(metadata)
            broken['running_dut_executables'][0]['sha256'] = 'different'
            with self.assertRaisesRegex(RuntimeError, 'digest'):
                validate_executables(broken, expected, hashes, 'revision')
            with self.assertRaisesRegex(RuntimeError, 'revision'):
                validate_executables(metadata, expected, hashes, 'different')


class MatchedRawEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.base = Path(self.directory.name)
        self.root = self.base / 'implementation'
        self.baseline = self.base / 'baseline'

    def write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value if isinstance(value, str) else json.dumps(value))

    def fixture(self, kind='onvm-af-xdp', length=2):
        p = plan(kind, length)
        relative = f'points/{kind}/{length}/64/run'
        output = self.base / relative
        expected = expected_executables(p, self.base / 'inputs', self.root, self.baseline)
        actual = [{'path': name, 'pid': 100 + i, 'sha256': 'sha'} for i, name in enumerate(expected.elements())]
        metadata = {'implementation_git_sha': 'revision', 'running_dut_executables': actual,
                    'generator_command': ['source', '--queues', '11', '--flows', '56']}
        affinity = {'dut': [{'pid': item['pid'], 'tid': item['pid'], 'measured': [24 if i == 0 else p['nf_cores'][i - 1]]}
                            for i, item in enumerate(actual)],
                    'generator': [{'pid': 500, 'tid': 500, 'measured': [23]}]}
        config = {'DUT_AF_XDP': 'native0', 'DUT_DPDK': 'onvm0'}
        efficiency = {phase: [{'irq': 77, 'role': 'DUT_DPDK', 'cpus': '29'}] for phase in ('irqs_before', 'irqs_after')}
        steering = {'restored': True, 'queue_plan': {'onvm0': {'0': {'irq': 77, 'cpu': 29}}}}
        self.write(self.base / 'inputs/matched.env', 'DUT_AF_XDP=native0\nDUT_DPDK=onvm0\n')
        self.write(output / 'metadata.json', metadata)
        self.write(output / 'raw/paper-thread-affinity.json', affinity)
        self.write(output / 'raw/paper-efficiency.json', efficiency)
        self.write(output / 'raw/state/capacity-steering.json', steering)
        self.write(output / 'generator/result.json', {'offered_packets': 100, 'received_packets': 100, 'warmup_received_packets': 20})
        self.write(output / 'point.json', {'offered_packets': 100, 'received_packets': 100})
        port = {'baseline_port_configuration': True, 'port': 0, 'driver': 'net_af_xdp' if kind == 'onvm-af-xdp' else 'net_mlx5',
                'rx_queues': 1, 'tx_queues': 1}
        records = [port, {'baseline_descriptor_configuration': True, 'port': 0, 'rx_descriptors': 8192, 'tx_descriptors': 8192}]
        if kind == 'onvm-af-xdp':
            sock = {'af_xdp_pmd_socket': True, 'fd': 4, 'options_supported': True, 'zero_copy': True,
                    'statistics_supported': True, 'rx_invalid_descs': 0, 'tx_invalid_descs': 0}
            records += [dict(sock, phase='created'), dict(sock, phase='before-delete')]
        self.write(output / 'raw/manager.log', '\n'.join(map(json.dumps, records)) + '\n')
        self.write(output / 'raw/matched-baseline-audit.json', {'passed': True})
        for number in range(1, length + 1):
            mode, destination = ('out', 0) if number == length else ('next', number + 1)
            self.write(output / f'raw/nf{number}.log',
                       f'AMMA_NF_FINAL mode={mode} destination={destination} packets=120 benchmark_packets=120 hop_failures=0\n')
        record = {'relative': relative, 'evidence_file': 'point.json', 'related_evidence_sha256': related_files(output, p)}
        manifest = {'protocol': {'implementation_root': str(self.root), 'baseline_root': str(self.baseline), 'git_sha': 'revision'},
                    'sha256': {name: 'sha' for name in expected}}
        return p, output, record, manifest, metadata, affinity, efficiency, steering, config

    def test_independent_audit_replays_actual_nf_and_xsk_evidence(self):
        for kind in ('stock-onvm', 'onvm-af-xdp'):
            for length in range(1, 5):
                p, output, record, manifest, *_ = self.fixture(kind, length)
                audit_point(self.base, record, p, manifest)

    def test_raw_tampering_cannot_pass_even_with_valid_summary(self):
        p, output, record, manifest, *_ = self.fixture()
        path = output / 'raw/nf1.log'
        path.write_text(path.read_text().replace('hop_failures=0', 'hop_failures=1'))
        with self.assertRaisesRegex(RuntimeError, 'evidence changed'):
            audit_point(self.base, record, p, manifest)
        record['related_evidence_sha256'] = related_files(output, p)
        with self.assertRaisesRegex(ValueError, 'NF/socket audit failed'):
            audit_point(self.base, record, p, manifest)

    def test_raw_generator_count_mismatch_is_rejected(self):
        p, output, record, manifest, *_ = self.fixture()
        self.write(output / 'point.json', {'offered_packets': 100, 'received_packets': 99})
        with self.assertRaisesRegex(ValueError, 'generator accounting differs'):
            audit_point(self.base, record, p, manifest)

    def test_all_resource_boundaries_are_checked(self):
        p, _, _, _, metadata, affinity, efficiency, steering, config = self.fixture()
        validate_resources(metadata, p, affinity, efficiency, steering, config)
        for mutator in (
            lambda m, a, e, s: a['generator'][0].update(measured=[24]),
            lambda m, a, e, s: a['dut'][0].update(measured=[27]),
            lambda m, a, e, s: a['dut'][1].update(measured=[29]),
            lambda m, a, e, s: a['dut'].pop(),
            lambda m, a, e, s: e['irqs_after'][0].update(cpus='30'),
            lambda m, a, e, s: s.update(restored=False),
            lambda m, a, e, s: s['queue_plan']['onvm0'].update({'1': {'irq': 78, 'cpu': 29}}),
            lambda m, a, e, s: m.update(generator_command=['source', '--queues', '7', '--flows', '56']),
        ):
            m, a, e, s = copy.deepcopy((metadata, affinity, efficiency, steering))
            mutator(m, a, e, s)
            with self.assertRaises(RuntimeError):
                validate_resources(m, p, a, e, s, config)

    def test_missing_evidence_is_never_accepted(self):
        p, output, record, *_ = self.fixture()
        with self.assertRaisesRegex(RuntimeError, 'no related evidence'):
            verify_related(output, {})
        (output / 'raw/nf1.log').unlink()
        with self.assertRaises(FileNotFoundError):
            related_files(output, p)


class MatchedEndpointGateTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.base = Path(self.directory.name)
        self.protocol = {'experiment': '4-stock-kernel-subset', 'plans': all_plans(), 'planned_cases': 32,
                         'frame_sizes_including_fcs': [64, 1024], 'review_item_4_complete': False,
                         'excluded_components': {'real-FLASH': 'kernel required', 'AF_XDP-US': 'qualification required'}}
        (self.base / 'acquisition-manifest.json').write_text(json.dumps({'protocol': self.protocol}))
        self.state = {'status': 'qualified', 'points': []}
        for p in all_plans():
            if p['length'] not in (1, 4):
                continue
            for size in (64, 1024):
                relative = f"points/{p['kind']}/{p['length']}/{size}/qualification"
                folder = self.base / relative
                folder.mkdir(parents=True)
                point = {'correctness_pass': True, 'generator_rate_pass': True, 'cleanup_verified': True,
                         'offered_packets': 500000, 'received_packets': 500000, 'duration_seconds': 5,
                         'nf_count': p['length'], 'variant': p['variant'], 'frame_size': size}
                path = folder / 'point.json'
                path.write_text(json.dumps(point))
                self.state['points'].append({'relative': relative, 'evidence_file': 'point.json', 'evidence_sha256': ndr.digest(path),
                    'classification': 'valid', 'returncode': 0,
                    'identity': [p['kind'], p['length'], p['variant'], size, 100000, 5, 'qualification', 1]})

    def verify(self):
        (self.base / 'campaign-status.json').write_text(json.dumps(self.state))
        # The NF/socket replay itself is exercised with real raw fixtures above.
        with patch('report_matched_baselines.audit_point') as audit:
            result = validated_qualifications(self.base)
            self.assertEqual(16, audit.call_count)
            return result

    def test_all_sixteen_endpoints_required_without_a_complete_review_claim(self):
        result = self.verify()
        self.assertEqual(16, result['qualified_points'])
        self.assertFalse(result['review_item_4_complete'])
        self.assertEqual({'real-FLASH', 'AF_XDP-US'}, set(result['excluded_components']))

    def test_missing_duplicate_censored_and_wrong_chain_endpoints_fail(self):
        original = copy.deepcopy(self.state)
        for change in ('missing', 'duplicate', 'censored', 'chain'):
            self.state = copy.deepcopy(original)
            if change == 'missing':
                self.state['points'].pop()
            elif change == 'duplicate':
                self.state['points'].append(self.state['points'][0])
            elif change == 'censored':
                self.state['points'][0]['classification'] = 'source_censored'
            else:
                self.state['points'][0]['identity'][1] = 5
            with self.assertRaises(ValueError):
                self.verify()

    def test_cannot_remove_flash_and_userspace_limitations(self):
        self.protocol['review_item_4_complete'] = True
        (self.base / 'acquisition-manifest.json').write_text(json.dumps({'protocol': self.protocol}))
        with self.assertRaisesRegex(ValueError, 'limitations'):
            self.verify()


if __name__ == '__main__':
    unittest.main()
