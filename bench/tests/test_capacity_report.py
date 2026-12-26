"""Selected three-run paper tables must reject tampering and missing evidence."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('capacity_report',ROOT/'bench/paper/capacity_report.py')
report=importlib.util.module_from_spec(spec);spec.loader.exec_module(report)


class CapacityReportTests(unittest.TestCase):
    def fixture(self,base):
        records=[]
        for repetition in [1,2,3]:
            relative=f'final/xdp_tx/frame-64/rate-1000/run-{repetition}'
            directory=base/relative;directory.mkdir(parents=True)
            point={metric:float(repetition) for metric in report.METRICS}
            point.update(variant='xdp_tx',frame_size=64,repetition=repetition,duration_seconds=30,
                correctness_pass=True,generator_rate_pass=True,cleanup_verified=True,capacity_mode=True,
                errors=[],traffic_flows=56,generator_queues=11,dut_queues=8,zero_loss=False,
                sustainable=False,received_packets=repetition)
            path=directory/'point.json';path.write_text(json.dumps(point))
            records.append(dict(relative=relative,sha256=report.sha(path),classification='dut_loss',
                                duration_seconds=30,rate_pps=1000,repetition=repetition))
        return dict(points=records,cases={'xdp_tx/64':dict(complete=True,rate_pps=1000,
            repetitions=[r['relative'] for r in records],generator_upper_range_censored=True)})

    def test_selected_lossy_group_exports_without_hiding_censoring(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d);state=self.fixture(base);rows,sources=report.audited_rows(base,state)
            row=next(r for r in rows if r['metric']=='rx_mpps')
            self.assertEqual((row['minimum'],row['median'],row['maximum']),(1,2,3))
            self.assertFalse(row['all_runs_zero_loss']);self.assertTrue(row['generator_upper_range_censored'])
            self.assertEqual(len(sources),3)
            state['cases']['xdp_tx/64']['complete']=False
            self.assertEqual(report.audited_rows(base,state),([],{}))

    def test_changed_point_or_invalid_collector_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d);state=self.fixture(base);record=state['points'][0]
            path=base/record['relative']/'point.json'
            point=json.loads(path.read_text());point['generator_rate_pass']=False
            path.write_text(json.dumps(point))
            with self.assertRaises(ValueError):report.audited_rows(base,state)
            record['sha256']=report.sha(path)
            with self.assertRaises(ValueError):report.audited_rows(base,state)

    def test_long_run_source_limit_is_reported_after_successful_calibration(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d);state=self.fixture(base)
            state['cases']['xdp_tx/64']['generator_upper_range_censored']=False
            state['points'].append(dict(relative='final/rejected',variant='xdp_tx',frame_size=64,
                phase='final',classification='generator_censored'))
            rows,_=report.audited_rows(base,state)
            self.assertTrue(all(r['generator_upper_range_censored'] and r['long_run_source_censored'] for r in rows))
            self.assertFalse(any(r['calibration_source_censored'] for r in rows))

    def test_undefined_latency_does_not_generate_a_complete_figure(self):
        with tempfile.TemporaryDirectory() as d:
            generated,pending=report.figures(Path(d),[])
            self.assertEqual(generated,[]);self.assertEqual(len(pending),18)

    def test_one_nf_native_points_cannot_be_relabelled_as_two(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d);state=self.fixture(base)
            state['cases']['combined_manager_native_only/64']=state['cases'].pop('xdp_tx/64')
            state['nf_counts']={'combined_manager_native_only':2}
            for record in state['points']:
                path=base/record['relative']/'point.json';p=json.loads(path.read_text())
                p.update(variant='combined_manager_native_only',nf_count=1)
                path.write_text(json.dumps(p));record['sha256']=report.sha(path)
            with self.assertRaises(ValueError):report.audited_rows(base,state)


if __name__=='__main__':unittest.main()
