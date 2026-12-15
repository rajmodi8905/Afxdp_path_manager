"""NF-failure timeline (E6): event matching, gap estimation and the emitters."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nfkill_timeline as timeline  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
MS = 1_000_000
T0 = 1_765_600_000_000_000_000          # CLOCK_REALTIME ns of the series start
RATE = 1_000_000                        # offered packets per second


def event(name, t, service, **fields):
    record = {'onvm_supervision': True, 'event': name, 'realtime_ns': t, 'service': service}
    record.update(fields)
    return json.dumps(record, separators=(',', ':'))


def series_text(gap_start, gap_end, start=T0, seconds=10, interval_ms=100, warmup_s=2):
    """Cumulative counters at RATE with delivery stopped in [gap_start, gap_end)."""
    lines = ['realtime_ns,monotonic_ns,warmup_offered,warmup_received,measured_offered,measured_received']
    switch = start + warmup_s * 1_000_000_000

    def delivered(t):
        flowing = (t - start) - max(0, min(t, gap_end) - gap_start)
        return flowing * RATE // 1_000_000_000

    def offered(t):
        return (t - start) * RATE // 1_000_000_000

    for i in range(seconds * 1000 // interval_ms + 1):
        t = start + i * interval_ms * MS
        cut = min(t, switch)
        w_off, w_rx = offered(cut), delivered(cut)
        lines.append(f'{t},{i},{w_off},{w_rx},{offered(t) - w_off},{delivered(t) - w_rx}')
    return '\n'.join(lines) + '\n'


def kill_trial_log(kill):
    """SIGKILL of service 2 (pid 4242), restarted as pid 5151."""
    return '\n'.join([
        '[AFXDP INFO] ONVM control plane ready: 2-NF standard shared ABI chain',
        event('nf_starting', T0 - 20_000 * MS, 2, instance=2, pid=4242, generation=0),
        event('nf_ready', T0 - 19_900 * MS, 2, instance=2, pid=4242, generation=0),
        '{"port":"port1","rx_packets":10}',
        event('nf_exit_detected', kill + 8_500_000, 2, instance=2, pid=4242, generation=0,
              exit_code=None, signal=9),
        '[AFXDP WARN] supervised ONVM NF service 2 exited; restarting',
        event('reclaim_start', kill + 8_600_000, 2, instance=2, cause='exit_detected'),
        event('reclaim_done', kill + 9_900_000, 2, instance=2, cause='exit_detected', quiescent=True,
              frames_reclaimed=1234, rx_ring_frames=1200, tx_ring_frames=34),
        event('restart_spawned', kill + 11 * MS, 2, pid=5151, previous_pid=4242, generation=1),
        event('nf_starting', kill + 640 * MS, 2, instance=3, pid=5151, generation=1),
        event('nf_ready', kill + 700 * MS, 2, instance=3, pid=5151, generation=1),
        event('first_packet_after_restart', kill + 1702 * MS, 2, instance=3, pid=5151, generation=1,
              nf_tx=32, nf_rx=16384),
        # Orderly shutdown at the end of the run: not part of the failure.
        event('reclaim_start', kill + 25_000 * MS, 2, instance=3, cause='nf_stopping'),
        event('reclaim_done', kill + 25_001 * MS, 2, instance=3, cause='nf_stopping', quiescent=True,
              frames_reclaimed=0, rx_ring_frames=0, tx_ring_frames=0),
    ]) + '\n'


def term_trial_log(kill):
    """SIGTERM of service 1 (pid 4141): the NF's stop message reclaims before the exit."""
    return '\n'.join([
        event('nf_exit_detected', kill + 1 * MS, 2, instance=2, pid=9999, generation=0,
              exit_code=1, signal=None),   # an unrelated exit, not the signalled pid
        event('reclaim_start', kill + 3 * MS, 1, instance=1, cause='nf_stopping'),
        event('reclaim_done', kill + 4_200_000, 1, instance=1, cause='nf_stopping', quiescent=True,
              frames_reclaimed=512, rx_ring_frames=500, tx_ring_frames=12),
        event('nf_exit_detected', kill + 12 * MS, 1, instance=0, pid=4141, generation=0,
              exit_code=0, signal=None),
        event('restart_spawned', kill + 13_100_000, 1, pid=6161, previous_pid=4141, generation=1),
        event('nf_starting', kill + 600 * MS, 1, instance=4, pid=6161, generation=1),
        event('nf_ready', kill + 650 * MS, 1, instance=4, pid=6161, generation=1),
        event('first_packet_after_restart', kill + 1660 * MS, 1, instance=4, pid=6161,
              generation=1, nf_tx=1, nf_rx=900),
    ]) + '\n'


class TimelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def point(self, name, log, series=None, kill_json=None, summary=None):
        point = self.base / name
        (point / 'raw').mkdir(parents=True)
        (point / 'raw/manager.log').write_text(log)
        if series is not None:
            (point / 'raw/rx-series.csv').write_text(series)
        if kill_json is not None:
            (point / 'kill.json').write_text(json.dumps(kill_json))
        if summary is not None:
            (point / 'measurement-summary.json').write_text(json.dumps(summary))
        return point

    def kill_point(self):
        kill = T0 + 5_037 * MS
        point = self.point('t01', kill_trial_log(kill), series_text(kill, kill + 1705 * MS),
                           {'kill_realtime_ns': kill, 'signal': 'KILL', 'pid': 4242, 'nf': 'bridge'},
                           {'offered_packets': 30_000_000, 'received_packets': 27_960_000,
                            'offered_mpps': 1.0})
        return point, kill

    def test_sigkill_trial_is_split_into_phases(self):
        point, kill = self.kill_point()
        trial = timeline.analyze_point(point)
        self.assertEqual(trial['signal'], 'KILL')
        self.assertEqual((trial['service'], trial['killed_pid'], trial['new_pid']), (2, 4242, 5151))
        self.assertEqual(trial['exit_signal'], 'KILL')
        expected = dict(detection_ms=8.5, first_reaction_ms=8.5, reclaim_ms=1.3, frames_reclaimed=1234,
                        exit_to_restart_ms=2.5, restart_to_starting_ms=629.0, starting_to_ready_ms=60.0,
                        restart_to_ready_ms=689.0, ready_to_first_packet_ms=1002.0,
                        kill_to_first_packet_ms=1702.0, summary_outage_ms=2040.0)
        for key, value in expected.items():
            self.assertEqual(trial[key], value, key)
        self.assertEqual(trial['reclaim_cause'], 'exit_detected')
        self.assertEqual(trial['events']['reclaim_start'], kill + 8_600_000)   # not the shutdown reclaim

    def test_gap_from_100ms_bins_is_interpolated_inside_edge_bins(self):
        point, _ = self.kill_point()
        trial = timeline.analyze_point(point)
        self.assertAlmostEqual(trial['gap_ms'], 1705.0, delta=0.01)
        self.assertAlmostEqual(trial['gap_start_after_kill_ms'], 0.0, delta=0.01)
        self.assertAlmostEqual(trial['gap_end_after_kill_ms'], 1705.0, delta=0.01)
        self.assertEqual(trial['series_interval_ms'], 100.0)
        self.assertEqual(trial['gap_bins'], 17)
        self.assertAlmostEqual(trial['gap_lost_packets'], 1_705_000, delta=2)
        self.assertTrue(trial['recovered'])

    def test_gap_is_relative_to_pre_kill_delivery_ratio(self):
        kill = T0 + 5_000 * MS
        rows = timeline.parse_series(series_text(kill, kill + 300 * MS))
        lossy = [(t, offered, round(received * 0.99)) for t, offered, received in rows]
        gap = timeline.traffic_gap(lossy, kill)
        self.assertAlmostEqual(gap['baseline_delivery_ratio'], 0.99, places=4)
        self.assertAlmostEqual(gap['gap_ms'], 300.0, delta=0.2)

    def test_no_gap_and_unrecovered_gap(self):
        kill = T0 + 5_000 * MS
        steady = timeline.traffic_gap(timeline.parse_series(series_text(0, 0)), kill)
        self.assertEqual((steady['gap_ms'], steady['gap_bins']), (0.0, 0))
        stuck = timeline.traffic_gap(timeline.parse_series(series_text(kill, T0 + 99 * 10**9)), kill)
        self.assertFalse(stuck['recovered'])
        self.assertIn('traffic had not recovered by the end of the series', stuck['warnings'])

    def test_sigterm_reclaim_precedes_exit_and_pid_selects_the_signalled_nf(self):
        kill = T0 + 4_000 * MS
        point = self.point('t02', term_trial_log(kill), series_text(kill + 1 * MS, kill + 1660 * MS))
        (self.base / 't02.log').write_text(
            'starting\n## signalled simple_forward pid=4141 SIGTERM at 12.004s '
            f'kill_realtime_ns={kill}\n')
        (self.base / 'series.tsv').write_text(
            'trial\tvariant\tsignal\tnf\tsignalled_at_s\n'
            't02\tcombined_manager_onvm_only\tTERM\tsimple_forward\t12.004\n')
        trial = timeline.analyze_point(point)
        self.assertEqual((trial['signal'], trial['nf']), ('TERM', 'simple_forward'))
        self.assertEqual((trial['service'], trial['killed_pid'], trial['exit_code']), (1, 4141, 0))
        self.assertEqual(trial['first_reaction_ms'], 3.0)
        self.assertEqual(trial['detection_ms'], 12.0)
        self.assertEqual(trial['reclaim_ms'], 1.2)
        self.assertEqual(trial['reclaim_cause'], 'nf_stopping')
        self.assertEqual(trial['frames_reclaimed'], 512)
        self.assertEqual(trial['ready_to_first_packet_ms'], 1010.0)
        self.assertAlmostEqual(trial['gap_ms'], 1659.0, delta=0.01)
        self.assertTrue(trial['kill_source'].endswith('t02.log'))

    def test_missing_series_and_kill_time_keep_the_manager_phases(self):
        kill = T0 + 5_037 * MS
        point = self.point('t03', kill_trial_log(kill))
        trial = timeline.analyze_point(point)
        self.assertIsNone(trial['detection_ms'])
        self.assertIsNone(trial['kill_to_first_packet_ms'])
        self.assertEqual(trial['restart_to_ready_ms'], 689.0)
        self.assertIsNone(trial.get('gap_ms'))
        self.assertIn('no kill time: kill-relative metrics omitted', trial['warnings'])
        self.assertIn('no raw/rx-series.csv (run without BENCH_RX_SERIES=1)', trial['warnings'])

    def test_summary_and_json_output_over_a_series_directory(self):
        self.kill_point()
        kill = T0 + 4_000 * MS
        self.point('t02', term_trial_log(kill), series_text(kill + 1 * MS, kill + 1660 * MS),
                   {'kill_realtime_ns': kill, 'signal': 'TERM', 'pid': 4141})
        output = self.base / 'timeline.json'
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            self.assertEqual(timeline.main([str(self.base), '--json', str(output)]), 0)
        document = json.loads(output.read_text())
        self.assertEqual([t['trial'] for t in document['trials']], ['t01', 't02'])
        summary = document['summary']
        self.assertEqual(summary['all']['detection_ms'],
                         {'n': 2, 'median': 10.25, 'min': 8.5, 'max': 12.0})
        self.assertEqual(summary['signal_trials'], {'KILL': 1, 'TERM': 1})
        self.assertEqual(summary['by_signal']['TERM']['reclaim_ms']['median'], 1.2)
        self.assertIn('detection_ms', printed.getvalue())
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            timeline.main([str(self.base), '--kill-ns', '1'])


class EmitterTests(unittest.TestCase):
    def test_measure_point_series_option_is_opt_in(self):
        spec = importlib.util.spec_from_file_location('measure_point_rx', ROOT / 'bench/paper/measure_point.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.rx_series_arguments({}, '/r/raw'), [])
        self.assertEqual(module.rx_series_arguments({'BENCH_RX_SERIES': '0'}, '/r/raw'), [])
        self.assertEqual(module.rx_series_arguments({'BENCH_RX_SERIES': '1'}, '/r/raw'),
                         ['--rx-series', '/r/raw/rx-series.csv', '--rx-series-interval-ms', '100'])
        self.assertEqual(module.rx_series_arguments(
            {'BENCH_RX_SERIES': '1', 'BENCH_RX_SERIES_INTERVAL_MS': '50'}, '/r/raw')[-1], '50')
        with self.assertRaises(RuntimeError):
            module.rx_series_arguments({'BENCH_RX_SERIES': '1', 'BENCH_RX_SERIES_INTERVAL_MS': '5'}, '/r')

    def test_manager_event_formats_are_json_the_analyzer_reads(self):
        """Expand each supervision_event() format in the C source with sample values."""
        source = (ROOT / 'onvm/onvm_mgr/afxdp/onvm_combined_control.c').read_text()

        def literal(text):
            parts = re.findall(r'"((?:[^"\\]|\\.)*)"|(PRIu64)', text)
            joined = ''.join(p if p or not macro else 'lu' for p, macro in parts)
            return joined.encode().decode('unicode_escape')

        prefix_call = re.search(r'printf\(("\{\\"onvm_supervision.*?),\s*\n\s*event,', source, re.S)
        prefix = literal(prefix_call.group(1))
        calls = re.findall(r'supervision_event\((?!const)(.*?)\);', source, re.S)
        names = set(re.findall(r'(?:supervision_event|report_nf_lifecycle)\((?:ctl, )?"(\w+)"', source))
        self.assertEqual(names, {'reclaim_start', 'reclaim_done', 'nf_exit_detected', 'restart_spawned',
                                 'first_packet_after_restart', 'nf_starting', 'nf_ready'})
        self.assertEqual(len(calls), 7)
        for call in calls:
            rest = re.split(r',\s*(?=")', call, maxsplit=1)[1]
            fields = literal(re.match(r'\s*((?:"(?:[^"\\]|\\.)*"\s*|PRIu64\s*)+)', rest).group(1))
            values = []
            for match in re.finditer(r'(")?%l?(u|d|s)', fields):
                quoted = match.group(1) is not None and match.group(2) == 's'
                values.append('exit_detected' if quoted else ('null' if match.group(2) == 's' else 7))
            fields = re.sub(r'%l(u|d)', r'%\1', fields)
            line = prefix.replace('%lu', '%d') % ('reclaim_start', T0, 2) + fields % tuple(values) + '}'
            record = timeline.parse_events(line)
            self.assertEqual(len(record), 1, line)
            self.assertEqual(record[0]['realtime_ns'], T0)


if __name__ == '__main__':
    unittest.main()
