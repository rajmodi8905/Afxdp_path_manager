"""P4 adapter placement, audit and harness registration (no root, NIC or build)."""

import ast
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import adapter_audit
from adapter_plan import plan, xpm_roles, WORKLOAD_MODES
sys.path.insert(0, str(ROOT / 'bench/p5'))
import accounting

DELIVERED = 1000


def port_records():
    records = []
    for port in (0, 1):
        records += [{'baseline_port_configuration': True, 'port': port, 'driver': 'net_af_xdp',
                     'rx_queues': 1, 'tx_queues': 1},
                    {'baseline_descriptor_configuration': True, 'port': port, 'rx_descriptors': 8192,
                     'tx_descriptors': 8192}]
        for phase in ('created', 'process-exit'):
            records.append({'af_xdp_pmd_socket': True, 'phase': phase, 'fd': 40 + port, 'options_supported': True,
                            'zero_copy': True, 'statistics_supported': True, 'rx_dropped': 0,
                            'rx_invalid_descs': 0, 'tx_invalid_descs': 0, 'rx_ring_full': 0})
    records.append({'baseline_packet_pool_geometry': True, 'chunks': 1, 'base_page_aligned': True})
    return records


def nf_log(nf, packets=DELIVERED + 5, hop_failures=0, foreign=0):
    args = nf['args']
    mode = 'next' if '--next-service' in args else 'out'
    destination = int(args[args.index('--next-service' if mode == 'next' else '--out-port') + 1])
    lines = []
    if nf['binary'] == 'onvm_native_adapter_nf':
        types = args[args.index('--native') + 1].split(',')
        first = int(args[args.index('--first-position') + 1]) if '--first-position' in args else 0
        stages = [{'type': kind, 'position': first + i, 'packets': packets, 'benchmark_packets': packets,
                   'hop_failures': hop_failures, 'outside_umem': 0, 'drop': 0, 'next': packets, 'tonf': 0,
                   'out': 0} for i, kind in enumerate(types)]
        lines.append(json.dumps({'xpm_adapter_nf': True, 'service': nf['service'], 'mode': mode,
                                 'destination': destination, 'onvm_hop': '--onvm-hop' in args,
                                 'packets': packets, 'onvm_benchmark_packets': packets, 'onvm_hop_failures': 0,
                                 'unsupported_mbuf': 0, 'foreign_pool': foreign, 'native_drops': 0,
                                 'to_nf': 0, 'out': packets, 'stages': stages}))
        if '--pool-sample-ms' in args:
            lines.append(json.dumps({'xpm_adapter_pool': True, 'service': nf['service'], 'pool_size': 32767,
                                     'samples': 900, 'in_use_min': 3000, 'in_use_max': 5000}))
    lines.append(f'AMMA_NF_FINAL mode={mode} destination={destination} packets={packets} '
                 f'benchmark_packets={packets} hop_failures={hop_failures}')
    return '\n'.join(lines) + '\n'


def upstream_log(nf, received=DELIVERED + 300, forwarded=DELIVERED + 5, dropped=0, tag=None):
    return ('\x1b[2J\x1b[1;1HNF Activity summary\n' + '-' * 20 + f'\nNF tag: {tag or nf["binary"].replace("nf_router", "router")}\n'
            f'NF instance ID: {nf["service"]}\nNF service ID: {nf["service"]}\nNF assigned core: {nf["core"]}\n'
            f'RX total: {received}\nRX total dropped: 0\nNF sent out: 0\nNF sent to NF: {forwarded}\n'
            f'NF dropped: {dropped}\nNF next: 0\n')


def workload_logs(raw, mode, second='aes_encrypt', **scan):
    """Logs of one clean scan, encrypt and monitor point on the adapter."""
    for nf in plan(mode, workload=True, second=second)['nfs']:
        path = raw / f"nf{nf['service']}.log"
        if nf['binary'] != 'onvm_native_adapter_nf':
            path.write_text(upstream_log(nf, **(scan if nf['service'] == 1 else {'received': DELIVERED + 5})))
            continue
        lines, monitors = [], []
        for line in nf_log(nf).splitlines():
            entry = json.loads(line) if line.startswith('{') else None
            if entry and entry.get('xpm_adapter_nf'):
                for stage in entry['stages']:
                    stage.update(benchmark_packets=0)
                    monitors.append(json.dumps({'native_monitor': stage['position'], 'nf_id': stage['position'],
                                                'packets': DELIVERED + 5, 'ipv4_l4_packets': DELIVERED + 5,
                                                'table_overflow': 0, 'flow_packet_sum': DELIVERED + 5}))
                line = json.dumps(entry)
            lines.append(line.replace(f'benchmark_packets={DELIVERED + 5}', 'benchmark_packets=0'))
        path.write_text('\n'.join(lines + monitors) + '\n')


class AdapterAuditTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.raw = Path(directory.name)

    def write_nfs(self, mode, **overrides):
        for nf in plan(mode)['nfs']:
            (self.raw / f"nf{nf['service']}.log").write_text(nf_log(nf, **overrides))

    def test_plans_match_xpm_core_budget_and_topology(self):
        xpm = xpm_roles()
        dedicated, fused = plan('dedicated'), plan('fused')
        for placement in (dedicated, fused):
            self.assertEqual(4, placement['hops'])
            self.assertTrue(set(placement['roles'].values()) <= set(range(23, 32)))
            self.assertLessEqual(placement['busy_polling_threads'], 8)
        self.assertEqual({26, 27}, {dedicated['roles']['native-1'], dedicated['roles']['native-2']})
        self.assertEqual({xpm['native-1'], xpm['native-2']}, {26, 27})
        for placement in (dedicated, fused):
            self.assertEqual(24, placement['manager_master_core'])
            self.assertEqual('24,25,28', placement['manager_lcores'])
            self.assertEqual(23, placement['roles']['irq'])
        self.assertEqual([30, 31, 26, 27], dedicated['nf_cores'])
        self.assertEqual([30, 31], fused['nf_cores'])
        self.assertEqual(6, dedicated['busy_polling_threads'])
        self.assertEqual(4, fused['busy_polling_threads'])

    def test_clean_dedicated_and_fused_points_pass(self):
        for mode, variant in (('dedicated', 'onvm_native_adapter'), ('fused', 'onvm_native_adapter_fused')):
            self.write_nfs(mode)
            errors, evidence = adapter_audit.audit_records(port_records(), self.raw, variant, DELIVERED, 64)
            self.assertEqual([], errors, mode)
            self.assertEqual('not instrumented (timing build)', evidence['tx_zero_copy'])
            self.assertIn('pool_occupancy', evidence['nf_stages'][-1])

    def test_coverage_hop_and_pool_failures_are_reported(self):
        self.write_nfs('dedicated', packets=DELIVERED - 1)
        errors, _ = adapter_audit.audit_records(port_records(), self.raw, 'onvm_native_adapter', DELIVERED)
        self.assertTrue(any('coverage' in e for e in errors))
        self.write_nfs('dedicated', hop_failures=1)
        errors, _ = adapter_audit.audit_records(port_records(), self.raw, 'onvm_native_adapter', DELIVERED)
        self.assertTrue(any('hop' in e for e in errors))
        self.write_nfs('fused', foreign=3)
        errors, _ = adapter_audit.audit_records(port_records(), self.raw, 'onvm_native_adapter_fused', DELIVERED)
        self.assertIn('adapter: NF2 foreign_pool', errors)

    def test_port_and_socket_evidence_is_required(self):
        self.write_nfs('fused')
        records = [r for r in port_records() if r.get('port') != 1]
        errors, _ = adapter_audit.audit_records(records, self.raw, 'onvm_native_adapter_fused', DELIVERED)
        self.assertIn('adapter: two net_af_xdp ports with one RX/TX queue each required', errors)
        records = [dict(r, zero_copy=False) if r.get('af_xdp_pmd_socket') else r for r in port_records()]
        errors, _ = adapter_audit.audit_records(records, self.raw, 'onvm_native_adapter_fused', DELIVERED)
        self.assertIn('adapter: NIC XSK zero-copy/health inactive', errors)

    def test_tx_path_diagnostic_proves_or_refutes_zero_copy(self):
        self.write_nfs('dedicated')
        line = {'af_xdp_pmd_tx_path': True, 'queue': 0, 'umem_pool': 'MProc_pktmbuf_pool',
                'umem_pool_ptr': '0x1', 'umem_buffer': '0x2'}
        good = [dict(line, port_id=0, direct=0, copied=0), dict(line, port_id=1, direct=DELIVERED, copied=0)]
        errors, evidence = adapter_audit.audit_records(port_records() + good, self.raw, 'onvm_native_adapter',
                                                       DELIVERED)
        self.assertEqual([], errors)
        self.assertEqual('verified', evidence['tx_zero_copy'])
        copied = [good[0], dict(good[1], copied=7)]
        errors, evidence = adapter_audit.audit_records(port_records() + copied, self.raw, 'onvm_native_adapter',
                                                       DELIVERED)
        self.assertIn('adapter: PMD TX copied mbufs', errors)
        self.assertEqual('failed', evidence['tx_zero_copy'])
        split = [good[0], dict(good[1], umem_pool_ptr='0x9')]
        errors, _ = adapter_audit.audit_records(port_records() + split, self.raw, 'onvm_native_adapter', DELIVERED)
        self.assertIn('adapter: ports did not register one shared UMEM pool', errors)


class WorkloadTests(unittest.TestCase):
    """The scan, encrypt and monitor chain on the adapter."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.raw = Path(directory.name)

    def audit(self, mode):
        return adapter_audit.audit_records(port_records(), self.raw, WORKLOAD_MODES[mode], DELIVERED, 1518)

    def test_plan_keeps_the_forwarding_cores_and_xpm_nf_order(self):
        for mode in WORKLOAD_MODES:
            workload = plan(mode, workload=True)
            self.assertEqual(['payload_scan', 'aes_encrypt'], [nf['binary'] for nf in workload['nfs'][:2]])
            self.assertEqual([30, 31], workload['nf_cores'][:2])
            self.assertTrue(set(workload['nf_cores']) <= {26, 27, 30, 31})
            self.assertEqual(0, workload['hops'])
            native = [kind for nf in workload['nfs'][2:] for kind in nf['args'][1].split(',')]
            self.assertEqual(['flow_monitor'] * 2, native)
            self.assertEqual(plan(mode)['variant'], {'dedicated': 'onvm_native_adapter',
                                                     'fused': 'onvm_native_adapter_fused'}[mode])

    def test_clean_points_pass_and_reconcile_the_filter(self):
        result = {'traffic_mode': 'ipv4-udp', 'offered_packets': 1200, 'received_packets': 900,
                  'blocked_offered_packets': 300, 'blocked_delivered_packets': 0,
                  'warmup_offered_packets': 134, 'warmup_received_packets': 100,
                  'warmup_blocked_offered_packets': 34, 'warmup_blocked_delivered_packets': 0}
        for mode in WORKLOAD_MODES:
            workload_logs(self.raw, mode, dropped=334)
            errors, evidence = self.audit(mode)
            self.assertEqual([], errors, mode)
            self.assertEqual(334, evidence['nf_stages'][0]['dropped'])
            drops, errors = accounting.payload_scan_drops(self.raw, 'nf1.log')
            self.assertEqual((334, []), (drops, errors))
            monitors = [r for path in sorted(self.raw.glob('nf[0-9].log'))
                        for r in adapter_audit.json_lines(path)[0] if 'native_monitor' in r]
            report = accounting.e5_accounting(result, drops, monitors, 2)
            self.assertEqual([], report['errors'], mode)
            self.assertEqual(0, report['figures']['unintended_loss_packets'])
            for path in self.raw.glob('*.log'):
                path.unlink()

    def test_router_chain_uses_the_same_checks(self):
        with mock.patch.dict(os.environ, {'BENCH_E5_SECOND_NF': 'nf_router'}):
            for mode in WORKLOAD_MODES:
                workload_logs(self.raw, mode, second='nf_router', dropped=334)
                self.assertEqual([], self.audit(mode)[0], mode)
            path = self.raw / 'nf2.log'
            clean = path.read_text()
            path.write_text(clean.replace('NF dropped: 0', 'NF dropped: 1'))   # a stray frame of the switch
            self.assertEqual([], self.audit('fused')[0])
            path.write_text(clean.replace('NF dropped: 0', 'NF dropped: 17'))
            self.assertIn('adapter: NF2 dropped packets by action', self.audit('fused')[0])
        self.assertTrue(any('NF2 is not aes_encrypt' in e for e in self.audit('fused')[0]))
        route = Path(plan('fused', workload=True, second='nf_router')['nfs'][1]['args'][1])
        self.assertEqual(['LIST_SIZE 3', '0.0.0.1 3'], [route.read_text().splitlines()[i] for i in (0, -1)])

    def test_wrong_nf_missing_summary_and_lost_coverage_are_reported(self):
        workload_logs(self.raw, 'dedicated', tag='simple_forward')
        self.assertTrue(any('is not payload_scan' in e for e in self.audit('dedicated')[0]))
        workload_logs(self.raw, 'dedicated', forwarded=DELIVERED - 1)
        self.assertIn('adapter: NF1 packet coverage failed', self.audit('dedicated')[0])
        workload_logs(self.raw, 'dedicated')
        (self.raw / 'nf2.log').write_text('killed\n')
        self.assertTrue(any('NF2 is not aes_encrypt' in e for e in self.audit('dedicated')[0]))


class HarnessRegistrationTests(unittest.TestCase):
    """The variants are wired into the point runner, measurement and steering."""

    def literal(self, path, name):
        for node in ast.parse((ROOT / path).read_text()).body:
            if isinstance(node, ast.Assign) and any(getattr(t, 'id', None) == name for t in node.targets):
                return ast.literal_eval(node.value)
        raise AssertionError(name)

    def test_variants_are_registered_with_o2a_topology(self):
        variants = self.literal('bench/paper/measure_point.py', 'VARIANTS')
        o2a = variants['zero_copy_ipc_o2a']
        for variant, path_id in (('onvm_native_adapter', 13), ('onvm_native_adapter_fused', 14)):
            self.assertEqual(o2a[:3], variants[variant][:3])
            self.assertEqual((path_id, path_id, 4), variants[variant][3:])
            runners = self.literal('bench/paper/run_point.py', 'EXTRA_RUNNERS')
            self.assertEqual('baselines/onvm_native_adapter/run.sh', runners[variant])
        self.assertEqual(len({v[3] for v in variants.values()}), len(variants))  # path ids unique

    def test_workload_variants_share_the_xpm_workload_topology(self):
        variants = self.literal('bench/paper/measure_point.py', 'VARIANTS')
        modes = self.literal('bench/paper/run_point.py', 'ADAPTER_MODES')
        runners = self.literal('bench/paper/run_point.py', 'EXTRA_RUNNERS')
        for mode, variant in WORKLOAD_MODES.items():
            path_id = plan(mode, workload=True)['path_id']
            self.assertEqual(variants['e5_throughput_o2a'][:3], variants[variant][:3])
            self.assertEqual((path_id, path_id, 0), variants[variant][3:])
            self.assertEqual(mode, modes[variant])
            self.assertEqual('baselines/onvm_native_adapter/run.sh', runners[variant])

    def test_both_ports_steered_like_o2a(self):
        sys.path.insert(0, str(ROOT / 'bench/capacity'))
        from capacity_support import steered_roles
        for variant in ('onvm_native_adapter', 'onvm_native_adapter_fused', *WORKLOAD_MODES.values()):
            self.assertEqual(steered_roles('zero_copy_ipc_o2a'), steered_roles(variant))


class CampaignTests(unittest.TestCase):
    def test_plans_environment_and_expected_binaries(self):
        import adapter_campaign as campaign
        plans = campaign.all_plans()
        self.assertEqual(['xpm-o2a', 'adapter-dedicated', 'adapter-fused'], [p['kind'] for p in plans])
        self.assertTrue(all(p['length'] == 4 for p in plans))
        inputs, xpm, base = Path('/in'), Path('/xpm'), Path('/base')
        xpm_env = campaign.point_environment(plans[0], inputs, xpm, base, 'fixed')
        adapter_env = campaign.point_environment(plans[1], inputs, xpm, base, 'fixed')
        for key in ('BENCH_CONFIG', 'BENCH_CAPACITY_GENERATOR', 'BENCH_PAIRED_IRQ_CPU', 'BENCH_CAPACITY_MODE',
                    'BENCH_NATIVE_NFS', 'BENCH_ONVM_NFS'):
            self.assertEqual(xpm_env[key], adapter_env[key])   # same generator, profile, IRQ
        self.assertEqual('fixed', adapter_env['BENCH_ONVM_AFXDP_PMD'])
        self.assertNotIn('BENCH_ONVM_AFXDP_PMD', xpm_env)
        self.assertEqual('1', xpm_env['BENCH_REQUIRE_ZERO_COPY_AUDIT'])
        dedicated = campaign.expected_executables(plans[1], inputs, xpm, base, 'fixed')
        fused = campaign.expected_executables(plans[2], inputs, xpm, base, 'fixed')
        self.assertEqual([1, 2, 2], sorted(dedicated.values()))
        self.assertEqual([1, 1, 1], sorted(fused.values()))
        self.assertEqual(3, sum(campaign.expected_executables(plans[0], inputs, xpm, base, 'fixed').values()))
        self.assertEqual('23-31', campaign.CONFIG_OVERRIDES['DUT_BENCH_CPUS'])


if __name__ == '__main__':
    unittest.main()
