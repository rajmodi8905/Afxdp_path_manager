"""P4 adapter placement, audit and harness registration (no root, NIC or build)."""

import ast
import json
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import adapter_audit
from adapter_plan import plan, xpm_roles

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
        stages = [{'type': kind, 'position': i, 'packets': packets, 'benchmark_packets': packets,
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

    def test_both_ports_steered_like_o2a(self):
        sys.path.insert(0, str(ROOT / 'bench/capacity'))
        from capacity_support import steered_roles
        for variant in ('onvm_native_adapter', 'onvm_native_adapter_fused'):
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
