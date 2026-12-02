"""Guard final scope, censoring and independent result aggregation."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('capacity_campaign',ROOT/'bench/capacity/campaign.py')
capacity=importlib.util.module_from_spec(spec);spec.loader.exec_module(capacity)
sys.path.insert(0,str(ROOT/'bench/capacity'))
from capacity_support import audit_flows, verify_steering_listing, pause_parameters
from cpu_accounting import residency
from measure_point import audit_sequence_bitmap


class CapacityTests(unittest.TestCase):
    def test_pause_snapshot_is_explicit_and_complete(self):
        self.assertEqual(pause_parameters('Pause parameters:\nAutonegotiate:\toff\nRX:\t\ton\nTX:\t\ton\n'),dict(autoneg='off',rx='on',tx='on'))
        with self.assertRaises(RuntimeError):pause_parameters('RX: off\nTX: off\n')
    def test_silent_rule_truncation_cannot_pass_readback(self):
        listing='Filter: 100\nSrc MAC addr: 0A:C0:EB:BF:C0:00 mask: 00:00:00:00:00:00\nDest MAC addr: 08:C0:EB:BF:EF:CA mask: 00:00:00:00:00:00\nEthertype: 0x88B5 mask: 0x0\nAction: Direct to queue 0\n'
        verify_steering_listing(listing,'08:c0:eb:bf:ef:fa','08:c0:eb:bf:ef:ca',8,[100])
        with self.assertRaises(RuntimeError):verify_steering_listing(listing,'08:c0:eb:bf:ef:fa','08:c0:eb:bf:ef:ca',8,[100,101])
        with self.assertRaises(RuntimeError):verify_steering_listing(listing.replace('queue 0','queue 1'),'08:c0:eb:bf:ef:fa','08:c0:eb:bf:ef:ca',8,[100])
    def test_final_scope_and_independent_repetitions(self):
        planned=capacity.plan()
        self.assertEqual(len(planned),84)
        self.assertEqual(len(set(planned)),84)
        self.assertEqual({s for v,s,r in planned},{64,128,512,1024})
        self.assertNotIn('direct_internal_handoff',{v for v,s,r in planned})
        self.assertIn('kni_physical_recirculation',{v for v,s,r in planned})

    def test_loss_is_valid_but_source_censoring_never_completes_a_group(self):
        group=[dict(repetition=r,classification='dut_loss',duration_seconds=30) for r in (1,2,3)]
        self.assertTrue(capacity.group_complete(group))
        self.assertFalse(capacity.group_complete(group[:2]))
        self.assertFalse(capacity.group_complete([group[0]]*3))
        group[1]['classification']='generator_censored'
        self.assertFalse(capacity.group_complete(group))
        self.assertEqual(capacity.classify(dict(errors=['generator_rx_missed'],correctness_pass=False)), 'generator_censored')
        self.assertEqual(capacity.classify(dict(errors=['wrong_mac'],correctness_pass=False)), 'invalid')
        self.assertEqual(capacity.classify(dict(errors=[],correctness_pass=True,generator_rate_pass=True,
            sustainable=False,ordering_preserved=False)), 'ordering_observation')

    def test_rate_backoff_uses_actual_source_rate(self):
        self.assertEqual(capacity.next_rate({'offered_mpps':20},100000000),16000000)

    def test_missing_latency_stays_undefined_and_runs_are_not_pooled(self):
        summary=capacity.summarize([{'rx_mpps':v,'latency_p99_us':None} for v in (1,100,2)])
        self.assertEqual(summary['rx_mpps'],dict(median=2,min=1,max=100))
        self.assertIsNone(summary['latency_p99_us']['median'])

    def test_long_runs_remain_exactly_three_when_dut_loses_packets(self):
        worker=object.__new__(capacity.CapacityCampaign);worker.state={'cases':{}};calls=[]
        worker.update=lambda:None
        def point(v,s,rate,phase,rep,duration):
            calls.append((phase,rep,duration))
            return dict(classification='dut_loss',rate_pps=rate,repetition=rep,duration_seconds=duration,
                        relative=f'{phase}/{rep}',result={'zero_loss':False,'offered_mpps':1,'rx_mpps':.5})
        worker.point=point;worker.case('xdp_tx',64)
        self.assertEqual([c for c in calls if c[0]=='final'],[('final',r,30) for r in (1,2,3)])
        self.assertTrue(worker.state['cases']['xdp_tx/64']['complete'])
        self.assertFalse(worker.state['cases']['xdp_tx/64']['all_sustainable'])

    def test_sample_identity_must_have_been_received(self):
        with tempfile.TemporaryDirectory() as d:
            directory=Path(d)
            flows=[dict(flow=0,generator_queue=0,offered_packets=2,received_packets=1,
                        warmup_offered_packets=0,warmup_received_packets=0,latency_samples=1,bitmap='flow-00.bitset')]
            result={**flows[0], 'flows':1,'queues':1,'sample_stride':1}
            (directory/'flow-results.json').write_text(json.dumps(flows))
            (directory/'flow-00.bitset').write_bytes(b'\x01')
            samples=directory/'latency-samples.csv'
            samples.write_text('flow,sequence,latency_us\n0,0,5\n')
            self.assertEqual(audit_flows(directory,result,audit_sequence_bitmap,[5.]),[])
            samples.write_text('flow,sequence,latency_us\n0,1,5\n')
            self.assertIn('sample identity absent from received bitmap',audit_flows(directory,result,audit_sequence_bitmap,[5.]))
            (directory/'flow-results.json').write_text('[]')
            self.assertIn('missing or duplicated flow records',audit_flows(directory,result,audit_sequence_bitmap,[5.]))

    def test_cpu_residency_rejects_missing_or_inconsistent_counters(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'perf.csv'
            path.write_text('12000000000;;msr/mperf/\n24000000000;;msr/tsc/\n')
            result=residency(path,8,1,3000000000)
            self.assertEqual(result['active_core_equivalents'],4)
            self.assertEqual(result['dut_budget_utilization_pct'],50)
            with self.assertRaises(ValueError):residency(path,8,2,3000000000)
            path.write_text('<not supported>;;msr/mperf/\n24000000000;;msr/tsc/\n')
            with self.assertRaises(ValueError):residency(path,8,1,3000000000)
            path.write_text('25000000000;;msr/mperf/\n24000000000;;msr/tsc/\n')
            with self.assertRaises(ValueError):residency(path,8,1,3000000000)


if __name__=='__main__':unittest.main()
