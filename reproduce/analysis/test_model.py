"""Synthetic-input tests of the bottleneck model (paper/analysis/model.py)."""
import importlib.util
import io
import json
import math
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout

SPEC = importlib.util.spec_from_file_location('model', Path(__file__).with_name('model.py'))
M = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(M)

HZ = 2_000_000_000  # 2 GHz: 1 cycle = 0.5 ns


def thread(name, role, cpu, packets, busy_ns_per_packet, *, tid, index=-1, probe=0,
           aux_cycles=0, aux_iterations=0, idle_iterations=1000, idle_cycles=10_000):
    """A demand_profile record whose busy cycles are exactly D * packets."""
    busy_cycles = int(busy_ns_per_packet * packets * HZ / 1e9)
    busy_iterations = packets  # one packet per busy iteration (low load)
    busy_cycles += busy_iterations * probe
    return dict(demand_profile=True, thread=name, role=role, index=index, kind='polling',
                finished=True, tid=tid, cpu_planned=cpu, cpu_observed=cpu, busy_poll=True,
                tsc_hz=HZ, tsc_hz_measured=HZ, probe_cycles=probe,
                iterations=busy_iterations + aux_iterations + idle_iterations,
                busy_iterations=busy_iterations, busy_cycles=busy_cycles,
                aux_iterations=aux_iterations, aux_cycles=aux_cycles,
                total_cycles=busy_cycles + aux_cycles + idle_cycles, packets=packets,
                aux_items=aux_iterations, thread_cpu_ns=10**10, wall_ns=10**10)


def background(name, cpu, utilization, tid=99):
    return dict(demand_profile=True, thread=name, role='background', index=-1, kind='background',
                finished=True, tid=tid, cpu_planned=cpu, cpu_observed=cpu, busy_poll=True,
                tsc_hz=HZ, tsc_hz_measured=HZ, probe_cycles=0, iterations=0, busy_iterations=0,
                busy_cycles=0, aux_iterations=0, aux_cycles=0, total_cycles=0, packets=0,
                aux_items=0, thread_cpu_ns=int(utilization * 1e10), wall_ns=10**10)


def native_threads(packets=1_000_000, nf1_ns=40.0, spin=0):
    """Two-NF native chain: RX 30 ns, TX 50 ns (visits each packet twice), NFs."""
    return [
        thread('port0-rx', 'rx', 24, packets, 30.0, tid=1),
        thread('port0-tx', 'tx', 25, 2 * packets, 25.0, tid=2),  # 2 visits x 25 = 50 ns/pkt
        thread('native-nf-0', 'nf', 26, packets, 20.0, tid=3, index=0),
        thread('native-nf-1', 'nf', 27, packets, nf1_ns + spin, tid=4, index=1),
        background('manager', 28, 0.01),
    ]


def cpu_stat(cpu_busy, duration=30.0, clk=100):
    """/proc/stat snapshots giving each CPU the given busy fraction (system+softirq)."""
    before, after = {}, {}
    for cpu, (system, softirq) in cpu_busy.items():
        total = int(duration * clk)
        sys_ticks, soft_ticks = round(system * total), round(softirq * total)
        before[str(cpu)] = [0] * 8
        after[str(cpu)] = [0, 0, sys_ticks, total - sys_ticks - soft_ticks, 0, 0, soft_ticks, 0]
    return dict(before=before, after=after, duration_seconds=duration)


def write_point(base, name, threads, *, received=3_000_000, duration=30.0, rx_mpps=0.1,
                variant='combined_manager_native_only', irq=None, stat=None, spin=None):
    directory = Path(base) / name
    (directory / 'raw').mkdir(parents=True)
    lines = ['AFXDP_BUILD_INFO_BEGIN', 'profile_demand=1', '{"port":"port0","rx_packets":5}',
             '{"native_nf":0,"rx_packets":5}', 'not json {']
    if spin is not None:
        lines.append(json.dumps(dict(nf_spin=True, active=spin > 0, spin_ns=spin, spin_index=1)))
    lines.append(json.dumps(dict(demand_profile_summary=True, threads=len(threads))))
    lines += [json.dumps(t) for t in threads]
    (directory / 'raw/manager.log').write_text('\n'.join(lines) + '\n')
    summary = dict(variant=variant, frame_size=64, received_packets=received,
                   duration_seconds=duration, rx_mpps=rx_mpps)
    if spin:
        summary['model_perturbation'] = dict(nf_spin_ns=spin, nf_spin_index=1)
    (directory / 'point.json').write_text(json.dumps(summary))
    if irq is not None:
        (directory / 'raw/capacity-resource-plan.json').write_text(json.dumps(dict(
            dut_cpus='24-31', irq_plan={'eth0': {'0': dict(irq=100, cpu=irq)}})))
    if stat is not None:
        (directory / 'raw/paper-cpu-stat-snapshots.json').write_text(json.dumps(stat))
    return directory


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def model(self, *directories, **kwargs):
        return M.predict([M.load_point(d) for d in directories], **kwargs)

    def stage(self, model, name):
        return next(s for s in model['stages'] if s['name'] == name)

    def test_log_parsing_keeps_only_demand_records(self):
        point = M.load_point(write_point(self.base, 'p', native_threads()))
        self.assertEqual(4, len([t for t in point['threads'] if t['kind'] == 'polling']))
        self.assertEqual(1, len([t for t in point['threads'] if t['kind'] == 'background']))
        self.assertIsNotNone(point['profile'])

    def test_per_stage_demand_and_visits(self):
        model = self.model(write_point(self.base, 'p', native_threads()))
        self.assertAlmostEqual(30.0, self.stage(model, 'port0-rx')['d_ns'], places=6)
        tx = self.stage(model, 'port0-tx')
        self.assertAlmostEqual(50.0, tx['d_ns'], places=6)  # per pipeline packet
        self.assertAlmostEqual(2.0, tx['visits_per_packet'])
        # Empty iterations cost 10 cycles (5 ns); each of TX's two visits loses it.
        self.assertAlmostEqual(25.0, self.stage(model, 'port0-rx')['d_lower_ns'], places=6)
        self.assertAlmostEqual(40.0, tx['d_lower_ns'], places=6)
        self.assertAlmostEqual(1e3 / 40.0, model['bottleneck']['x_star_upper_mpps'], places=6)
        own = self.model(write_point(self.base, 'q', native_threads()), normalizer='own')
        self.assertAlmostEqual(25.0, self.stage(own, 'port0-tx')['d_ns'], places=6)

    def test_probe_cost_is_removed_and_lower_bound_uses_empty_iterations(self):
        threads = [thread('port0-rx', 'rx', 24, 1000, 30.0, tid=1, probe=20,
                          idle_iterations=1000, idle_cycles=1000 * 40)]
        model = self.model(write_point(self.base, 'p', threads))
        stage = self.stage(model, 'port0-rx')
        self.assertAlmostEqual(30.0, stage['d_ns'], places=6)             # probe 20 cycles removed
        self.assertAlmostEqual(30.0 + 10.0, stage['d_raw_ns'], places=6)  # 20 cycles = 10 ns
        self.assertAlmostEqual(30.0 + 10.0 - 20.0, stage['d_lower_ns'], places=6)  # empty pass 40 cycles

    def test_aux_iterations_count_by_default_only(self):
        threads = [thread('port0-rx', 'rx', 24, 1000, 30.0, tid=1),
                   thread('port0-tx', 'tx', 25, 1000, 10.0, tid=2, aux_cycles=1000 * 20,
                          aux_iterations=1000)]
        point = write_point(self.base, 'p', threads)
        self.assertAlmostEqual(20.0, self.stage(self.model(point), 'port0-tx')['d_ns'], places=6)
        self.assertAlmostEqual(10.0, self.stage(self.model(point), 'port0-tx')['d_busy_only_ns'], places=6)
        busy = self.model(point, include_aux=False)
        self.assertAlmostEqual(10.0, self.stage(busy, 'port0-tx')['d_ns'], places=6)

    def test_bottleneck_core_sums_shared_stages_and_background(self):
        threads = native_threads()
        threads[3]['cpu_observed'] = threads[3]['cpu_planned'] = 25  # NF1 shares the TX core
        model = self.model(write_point(self.base, 'p', threads))
        b = model['bottleneck']
        self.assertEqual(25, b['cpu'])
        self.assertAlmostEqual(90.0, b['d_ns'], places=6)
        self.assertAlmostEqual(1e3 / 90.0, b['x_star_mpps'], places=6)
        self.assertEqual(24, b['next_cpu'])
        manager = next(c for c in model['cores'] if c['cpu'] == 28)
        self.assertAlmostEqual(0.01, manager['background_utilization'])

    def test_kernel_demand_is_fitted_across_rates(self):
        # IRQ CPU 31 (no polling thread): u = 0.02 + 60 ns * pps.
        dirs = []
        for i, pps in enumerate((100_000, 300_000)):
            u = 0.02 + 60e-9 * pps
            dirs.append(write_point(self.base, f'p{i}', native_threads(packets=int(pps * 40)),
                                    received=int(pps * 30), irq=31,
                                    stat=cpu_stat({31: (u / 2, u / 2)})))
        model = self.model(*dirs)
        kernel = self.stage(model, 'kernel@31')
        self.assertEqual('fit', kernel['method'])
        self.assertAlmostEqual(60.0, kernel['d_ns'], delta=0.5)
        self.assertAlmostEqual(0.02, kernel['background_utilization'], delta=0.002)
        self.assertFalse(kernel['irq_and_softirq_only'])
        core = next(c for c in model['cores'] if c['cpu'] == 31)
        self.assertAlmostEqual((1 - 0.02) / 60.0 * 1e3, core['x_mpps'], delta=0.2)

    def test_single_rate_kernel_estimate_and_background_thread_subtraction(self):
        threads = native_threads()
        threads[-1]['cpu_planned'] = threads[-1]['cpu_observed'] = 23  # manager on the IRQ CPU
        pps = 100_000
        u = 0.01 + 80e-9 * pps  # manager 1% + kernel 80 ns/pkt
        model = self.model(write_point(self.base, 'p', threads, received=pps * 30, irq=23,
                                       stat=cpu_stat({23: (0.01, u - 0.01)})))
        kernel = self.stage(model, 'kernel@23')
        self.assertEqual('single-rate', kernel['method'])
        self.assertAlmostEqual(80.0, kernel['d_ns'], delta=0.5)
        self.assertTrue(any('one offered rate' in w for w in model['warnings']))

    def test_irq_on_a_polling_cpu_counts_only_irq_and_softirq(self):
        pps = 100_000
        model = self.model(write_point(self.base, 'p', native_threads(), received=pps * 30, irq=24,
                                       stat=cpu_stat({24: (0.95, 0.004)})))
        kernel = self.stage(model, 'kernel@24')
        self.assertTrue(kernel['irq_and_softirq_only'])
        self.assertAlmostEqual(40.0, kernel['d_ns'], delta=0.5)
        core = next(c for c in model['cores'] if c['cpu'] == 24)
        self.assertAlmostEqual(70.0, core['d_ns'], delta=0.5)

    def test_given_kernel_demand_background_and_extra_stage(self):
        model = self.model(write_point(self.base, 'p', native_threads(), irq=23),
                           kernel_demand={23: 120.0}, background={23: 0.5},
                           extra_stages={('onvm-nf-1', 30): 70.0})
        b = model['bottleneck']
        self.assertEqual(23, b['cpu'])  # (1 - 0.5) / 120 ns < 1 / 70 ns
        self.assertAlmostEqual(0.5 / 120.0 * 1e3, b['x_star_mpps'], places=6)
        self.assertEqual('given', self.stage(model, 'kernel@23')['method'])
        self.assertAlmostEqual(70.0, self.stage(model, 'onvm-nf-1')['d_ns'])

    def test_onvm_variants_warn_about_uninstrumented_nfs(self):
        model = self.model(write_point(self.base, 'p', native_threads(), variant='zero_copy_ipc_o2a'))
        self.assertTrue(any('ONVM NF processes' in w for w in model['warnings']))

    def test_poll_mode_counters_are_rejected(self):
        threads = native_threads()
        threads[0]['busy_poll'] = False
        with self.assertRaises(M.ModelError):
            self.model(write_point(self.base, 'p', threads))

    def test_t1_knee_and_curve(self):
        model = self.model(write_point(self.base, 'p', native_threads()))
        t1 = M.t1_curve(model, 'native-nf-1', w_max=200, w_step=10)
        # Others: TX core 50 ns is the maximum; NF1 at 40 ns -> knee at 10 ns.
        self.assertAlmostEqual(10.0, t1['knee_w_ns'], places=6)
        self.assertFalse(t1['nf_already_bottleneck'])
        self.assertAlmostEqual(20.0, t1['curve'][0]['x_star_mpps'], places=6)
        self.assertEqual(25, t1['curve'][0]['bottleneck_cpu'])
        last = t1['curve'][-1]
        self.assertEqual(200, last['w_ns'])
        self.assertAlmostEqual(1e3 / 240.0, last['x_star_mpps'], places=6)
        self.assertEqual(27, last['bottleneck_cpu'])
        self.assertEqual(21, len(t1['curve']))

    def test_t1_nf_already_bottleneck(self):
        model = self.model(write_point(self.base, 'p', native_threads(nf1_ns=80.0)))
        t1 = M.t1_curve(model, 'native-nf-1', w_max=0, w_step=10)
        self.assertTrue(t1['nf_already_bottleneck'])
        self.assertEqual(0.0, t1['knee_w_ns'])

    def test_t1_tolerates_a_zero_demand_core(self):
        threads = native_threads()
        threads[3] = thread('native-nf-1', 'nf', 27, 1_000_000, 0.0, tid=4, index=1,
                            idle_iterations=0, idle_cycles=0)
        model = self.model(write_point(self.base, 'p', threads))
        self.assertEqual(25, M.t1_predict(model, 'native-nf-1', 0)['bottleneck_cpu'])
        self.assertAlmostEqual(50.0, M.t1_curve(model, 'native-nf-1', 0, 10)['knee_w_ns'], places=6)

    def test_spin_check_measures_added_demand(self):
        base = write_point(self.base, 'w0', native_threads(), spin=0)
        spun = write_point(self.base, 'w200', native_threads(spin=200), spin=200)
        model = self.model(base)
        rows = M.spin_check(model, [M.load_point(spun)], 'native-nf-1')
        self.assertEqual(1, len(rows))
        self.assertAlmostEqual(200.0, rows[0]['added_ns'], places=4)
        self.assertAlmostEqual(0.0, rows[0]['error_ns'], places=4)

    def test_cli_predict_writes_json_tex_and_overload(self):
        point = write_point(self.base, 'p', native_threads())
        overload = write_point(self.base, 'o', native_threads(), rx_mpps=18.5)
        out, tex = self.base / 'model.json', self.base / 'model.tex'
        tex.write_text('% Generated\n\\expandafter\\def\\csname res@model-dc-onvm-64\\endcsname{77.0}\n')
        with redirect_stdout(io.StringIO()) as printed:
            M.main(['predict', str(point), '--json', str(out), '--overload', str(overload),
                    '--tex', str(tex), '--label', 'native-64'])
        result = json.loads(out.read_text())
        self.assertEqual(M.SCHEMA, result['schema'])
        self.assertEqual(25, result['bottleneck']['cpu'])
        self.assertAlmostEqual(18.5 / 20.0, result['overload']['ratio'], places=6)
        text = tex.read_text()
        self.assertIn('res@model-core-native-64\\endcsname{CPU~25}', text)
        self.assertIn('res@model-dc-native-64\\endcsname{50.0}', text)
        self.assertIn('res@model-pred-native-64\\endcsname{20.00}', text)
        self.assertIn('res@model-peak-native-64\\endcsname{18.50}', text)
        self.assertIn('res@model-dc-onvm-64\\endcsname{77.0}', text)  # merged, not replaced
        self.assertIn('bottleneck: CPU 25', printed.getvalue())

    def test_cli_t1_uses_w0_points_and_compares_observed_ceilings(self):
        w0 = write_point(self.base, 'w0', native_threads(), spin=0)
        w100 = write_point(self.base, 'w100', native_threads(spin=100), spin=100)
        over = write_point(self.base, 'o100', native_threads(), spin=100, rx_mpps=7.0)
        out = self.base / 't1.json'
        with redirect_stdout(io.StringIO()):
            M.main(['t1', str(w0), str(w100), '--overload', str(over), '--w-max', '300',
                    '--w-step', '50', '--json', str(out)])
        t1 = json.loads(out.read_text())['t1']
        self.assertAlmostEqual(10.0, t1['knee_w_ns'], places=6)
        self.assertAlmostEqual(100.0, t1['spin_check'][0]['added_ns'], places=4)
        observed = t1['observed'][0]
        self.assertEqual(100, observed['w_ns'])
        self.assertAlmostEqual(1e3 / 140.0, observed['predicted_mpps'], places=6)
        self.assertAlmostEqual(7.0, observed['observed_mpps'])

    def test_json_has_no_infinities(self):
        self.assertIsNone(M.jsonable(math.inf))
        self.assertEqual({'1': [None, 2]}, M.jsonable({1: [math.nan, 2]}))


if __name__ == '__main__':
    unittest.main()
