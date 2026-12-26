"""Only complete, selected, audited repetition groups enter paper tables."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'paper'))
import report


class ReportTests(unittest.TestCase):
    def points(self,phase='low-load',rate=1000):
        entries=[]
        for rep in range(1,6):
            record=dict(final=True,classification='sustainable',phase=phase,
                        variant='flash_vanilla',frame_size=64,rate_pps=rate,repetition=rep)
            point=dict(correctness_pass=True,generator_rate_pass=True,cleanup_verified=True,
                       duration_seconds=30,errors=[],zero_loss=True,
                       **{metric:float(rep) for metric in report.METRICS})
            entries.append((record,point))
        return entries

    def test_partial_and_duplicate_repetition_groups_are_not_published(self):
        points=self.points()
        self.assertFalse(report.group_rows(points[:4],{}))
        self.assertFalse(report.group_rows(points[:4]+[points[0]],{}))
        rows=report.group_rows(points,{})
        self.assertEqual(len(rows),len(report.METRICS))
        self.assertTrue(all((r['median'],r['q1'],r['q3'],r['minimum'],r['maximum'])==(3,2,4,1,5) for r in rows))

    def test_unselected_capacity_attempts_are_excluded(self):
        points=self.points('throughput-confirmation',2000)
        self.assertFalse(report.group_rows(points,{}))
        cases={'flash_vanilla/64':dict(sustainable_offered_pps=1000,zero_loss_offered_pps=1000)}
        self.assertFalse(report.group_rows(points,cases))
        cases['flash_vanilla/64']['sustainable_offered_pps']=2000
        rows=report.group_rows(points,cases)
        self.assertEqual({r['phase'] for r in rows},{'throughput-confirmation'})

    def test_loss_remains_explicit_and_zero_loss_confirmation_can_reuse_a_group(self):
        points=self.points('throughput-confirmation')
        cases={'flash_vanilla/64':dict(sustainable_offered_pps=1000,zero_loss_offered_pps=1000)}
        rows=report.group_rows(points,cases)
        self.assertEqual({r['phase'] for r in rows},{'throughput-confirmation','zero-loss-confirmation'})
        points[0][1]['zero_loss']=False
        rows=report.group_rows(points,cases)
        self.assertEqual({r['phase'] for r in rows},{'throughput-confirmation'})
        self.assertTrue(all(r['latency_distribution']=='delivered packets; loss present' for r in rows))

    def test_bad_cleanup_or_nonfinite_timing_rejects_the_whole_group(self):
        for change in ({'cleanup_verified':False},{'duration_seconds':float('nan')},
                       {'errors':['wrong_hop_count']},{'latency_p99_us':float('inf')}):
            points=self.points()
            points[0][1].update(change)
            with self.subTest(change=change),self.assertRaises(ValueError):
                report.group_rows(points,{})

    def test_loss_above_sustainable_threshold_is_reported_explicitly(self):
        points=self.points()
        for record,point in points:
            record['classification']='dut_loss'
            point['zero_loss']=False
        rows=report.group_rows(points,{})
        self.assertEqual(len(rows),len(report.METRICS))
        self.assertTrue(all(not row['all_runs_sustainable'] and not row['all_runs_zero_loss'] for row in rows))

    def test_zero_receive_metrics_are_undefined_rather_than_fabricated(self):
        points=self.points()
        points[0][0]['classification']='dut_loss'
        points[0][1].update(received_packets=0,zero_loss=False,latency_p99_us=None,
                            cycles_per_packet=None)
        rows=report.group_rows(points,{})
        missing=[r for r in rows if r['metric'] in ('latency_p99_us','cycles_per_packet')]
        self.assertTrue(all(r['median'] is None and r['metric_status'].startswith('undefined') for r in missing))


if __name__=='__main__':
    unittest.main()
