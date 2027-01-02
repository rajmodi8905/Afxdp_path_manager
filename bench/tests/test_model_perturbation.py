"""Guard the opt-in bottleneck-model knobs (T1 NF spin, T2 per-role IRQ CPU)."""
import argparse
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]


def load(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


run_point = load('paper_run_point', 'bench/paper/run_point.py')
ndrpdr = load('review_ndrpdr', 'bench/review/ndrpdr.py')
sys.path.insert(0, str(ROOT / 'bench/capacity'))
import capacity_support  # noqa: E402

NATIVE, O2A = 'combined_manager_native_only', 'zero_copy_ipc_o2a'


class RunPointPerturbation(unittest.TestCase):
    def test_unset_records_nothing(self):
        self.assertIsNone(run_point.model_perturbation({}, NATIVE))
        self.assertIsNone(run_point.model_perturbation({'BENCH_NF_SPIN_NS': ''}, NATIVE))

    def test_spin_needs_two_native_nfs_and_both_settings(self):
        env = {'BENCH_NF_SPIN_NS': '200', 'BENCH_NF_SPIN_INDEX': '1'}
        with self.assertRaises(ValueError):  # native-only launches one NF by default
            run_point.model_perturbation(env, NATIVE)
        settings = run_point.model_perturbation({**env, 'BENCH_NATIVE_NFS': '2'}, NATIVE)
        self.assertEqual(200, settings['nf_spin_ns'])
        self.assertEqual({'BENCH_NF_SPIN_NS': '200', 'BENCH_NF_SPIN_INDEX': '1'}, settings['environment'])
        self.assertEqual(1, run_point.model_perturbation(env, O2A)['nf_spin_index'])
        for bad in ({'BENCH_NF_SPIN_NS': '200'}, {**env, 'BENCH_NF_SPIN_INDEX': '2'},
                    {**env, 'BENCH_NF_SPIN_NS': '1000001'}, {**env, 'BENCH_NF_SPIN_NS': '-5'}):
            with self.assertRaises(ValueError):
                run_point.model_perturbation({**bad, 'BENCH_NATIVE_NFS': '2'}, NATIVE)
        with self.assertRaises(ValueError):
            run_point.model_perturbation(env, 'combined_manager_onvm_only')
        for variant in ('onvm_native_adapter', 'onvm_native_adapter_fused'):
            self.assertEqual(200, run_point.model_perturbation(env, variant)['nf_spin_ns'])

    def test_irq_override_needs_capacity_mode(self):
        env = {'BENCH_DUT_AF_XDP_IRQ_CPU': '30'}
        with self.assertRaises(ValueError):
            run_point.model_perturbation(env, O2A)
        settings = run_point.model_perturbation({**env, 'BENCH_CAPACITY_MODE': '1'}, O2A)
        self.assertEqual(30, settings['dut_af_xdp_irq_cpu'])

    def test_profiled_binary_is_detected_by_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / 'onvm_mgr_combined'
            binary.write_bytes(b'\0ELF...AFXDP_PROFILE_DEMAND=1\0')
            env = {'BENCH_MANAGER_BINARY': str(binary)}
            self.assertTrue(run_point.manager_binary_profiled(env, NATIVE))
            self.assertFalse(run_point.manager_binary_profiled(env, 'xdp_tx'))
            binary.write_bytes(b'\0ELF release\0')
            self.assertFalse(run_point.manager_binary_profiled(env, NATIVE))


class NdrpdrPerturbation(unittest.TestCase):
    def args(self, variants, **values):
        names = dict.fromkeys(ndrpdr.MODEL_OPTIONS)
        names.update(values)
        return argparse.Namespace(variants=variants, **names)

    def test_none_set_is_empty(self):
        self.assertEqual({}, ndrpdr.model_perturbation(self.args([NATIVE, 'xdp_tx']),
                                                       capacity_support.steered_roles))

    def test_spin_defaults_to_the_second_nf(self):
        env = ndrpdr.model_perturbation(self.args([NATIVE], nf_spin_ns=300), capacity_support.steered_roles)
        self.assertEqual({'BENCH_NF_SPIN_NS': '300', 'BENCH_NF_SPIN_INDEX': '1'}, env)
        for bad in (self.args([NATIVE, 'xdp_tx'], nf_spin_ns=300), self.args([NATIVE], nf_spin_index=1),
                    self.args([NATIVE], nf_spin_ns=300, nf_spin_index=2)):
            with self.assertRaises(ValueError):
                ndrpdr.model_perturbation(bad, capacity_support.steered_roles)

    def test_irq_role_must_be_steered_by_every_variant(self):
        env = ndrpdr.model_perturbation(self.args([O2A], dut_af_xdp_irq_cpu=30), capacity_support.steered_roles)
        self.assertEqual({'BENCH_DUT_AF_XDP_IRQ_CPU': '30'}, env)
        with self.assertRaises(ValueError):  # native-only steers no DUT_DPDK queue
            ndrpdr.model_perturbation(self.args([NATIVE], dut_dpdk_irq_cpu=30), capacity_support.steered_roles)


class CapacityIrqOverrides(unittest.TestCase):
    config = {'DUT_BENCH_CPUS': '23-31'}

    def overrides(self, variant, **env):
        with mock.patch.dict(os.environ, env, clear=False):
            for name in capacity_support.IRQ_ROLE_ENVIRONMENT.values():
                if name not in env:
                    os.environ.pop(name, None)
            return capacity_support.irq_role_overrides(self.config, capacity_support.steered_roles(variant))

    def test_o2a_steers_both_roles_and_port_mapping(self):
        self.assertEqual(['DUT_AF_XDP', 'DUT_DPDK'], capacity_support.steered_roles(O2A))
        self.assertEqual('port0', capacity_support.MANAGER_PORT_OF_ROLE['DUT_AF_XDP'])
        self.assertEqual({}, self.overrides(O2A))
        self.assertEqual({'DUT_AF_XDP': 30}, self.overrides(O2A, BENCH_DUT_AF_XDP_IRQ_CPU='30'))

    def test_rejects_unsteered_role_and_cpus_outside_the_dut(self):
        for variant, env in ((NATIVE, dict(BENCH_DUT_DPDK_IRQ_CPU='30')),
                             (O2A, dict(BENCH_DUT_AF_XDP_IRQ_CPU='5')),
                             (O2A, dict(BENCH_DUT_DPDK_IRQ_CPU='x'))):
            with self.assertRaises(RuntimeError):
                self.overrides(variant, **env)


if __name__ == '__main__':
    unittest.main()
