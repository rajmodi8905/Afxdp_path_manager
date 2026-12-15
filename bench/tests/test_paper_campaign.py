"""Prevent censored sources, missing repetitions and scope drift in acquisition."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'paper'))
import campaign


class CampaignTests(unittest.TestCase):
    def test_scope_accounts_for_41_supported_sizes_and_29_latency_cases(self):
        self.assertEqual(sum(campaign.supported(v,s) for v in campaign.RUNNERS for s in campaign.SIZES),41)
        self.assertEqual(sum(campaign.supported(v,s) for v in campaign.LATENCY_VARIANTS for s in campaign.SIZES),29)
        self.assertNotIn('direct_internal_handoff',campaign.RUNNERS)

    def test_generator_limits_cannot_be_classified_as_dut_loss(self):
        point=dict(errors=[],correctness_pass=True,generator_rate_pass=True,sustainable=True)
        self.assertEqual(campaign.classify(point),'sustainable')
        self.assertEqual(campaign.classify({**point,'sustainable':False}),'dut_loss')
        self.assertEqual(campaign.classify({**point,'generator_rate_pass':False}),'generator_censored')
        self.assertEqual(campaign.classify({**point,'correctness_pass':False,
                                         'errors':['generator_rx_missed']}),'generator_censored')
        self.assertEqual(campaign.classify({**point,'correctness_pass':False,
                                         'errors':['out_of_order_packets']}),'invalid')

    def test_low_load_is_five_independent_repetitions_for_every_supported_case(self):
        worker=object.__new__(campaign.Campaign)
        calls=[]
        def point(v,s,r,p,rep):
            calls.append((v,s,rep))
            return {'zero_loss':True},'sustainable'
        worker.point=point
        worker.low_load()
        self.assertEqual(len(calls),145)
        self.assertEqual(len(set(calls)),145)

    def test_authorized_loss_observations_do_not_stop_other_cases(self):
        worker=object.__new__(campaign.Campaign)
        worker.continue_on_loss=True
        calls=[]
        def point(v,s,r,p,rep):
            calls.append((v,s,rep))
            return {'zero_loss':False},'dut_loss'
        worker.point=point
        worker.low_load()
        self.assertEqual(len(set(calls)),145)
        self.assertEqual([c[2] for c in calls[:5]],[1,2,3,4,5])
        self.assertTrue(campaign.valid_group([({},'dut_loss')]*5))
        self.assertFalse(campaign.valid_group([({},'sustainable')]*4+[({},'generator_censored')]))

    def test_capacity_preserves_generator_censoring_and_five_long_confirmations(self):
        worker=object.__new__(campaign.Campaign)
        worker.state={'cases':{}}
        calls=[]
        def point(v,s,r,p,rep,duration=30):
            calls.append((r,p,rep,duration))
            kind='sustainable' if r<=1000000 else 'generator_censored'
            return {'zero_loss':True},kind
        worker.point=point
        worker.update=lambda:None
        worker.capacity('dpdk_l2fwd',64)
        result=worker.state['cases']['dpdk_l2fwd/64']
        self.assertTrue(result['complete'])
        self.assertTrue(result['capacity_ceiling_censored'])
        final=[c for c in calls if c[1]=='throughput-confirmation']
        self.assertEqual(len(final),5)
        self.assertTrue(all(c[3]==30 and c[0]<=1000000 for c in final))
        self.assertEqual({c[2] for c in final},{1,2,3,4,5})

    def test_missing_zero_loss_rate_is_recorded_without_stopping(self):
        worker=object.__new__(campaign.Campaign)
        worker.continue_on_loss=True
        worker.state={'cases':{}}
        calls=[]
        def point(v,s,r,p,rep,duration=30):
            calls.append((p,rep))
            return {'zero_loss':False},'sustainable'
        worker.point=point
        worker.update=lambda:None
        worker.capacity('dpdk_l2fwd',64)
        case=worker.state['cases']['dpdk_l2fwd/64']
        self.assertTrue(case['complete'])
        self.assertIsNone(case['zero_loss_offered_pps'])
        self.assertIn('not demonstrated',case['zero_loss_status'])
        self.assertEqual(sum(p=='zero-loss-confirmation' for p,r in calls),15)

    def test_unavailable_sustainable_rate_has_five_run_characterization(self):
        worker=object.__new__(campaign.Campaign)
        worker.continue_on_loss=True
        worker.state={'cases':{}}
        calls=[]
        def point(v,s,r,p,rep,duration=30):
            calls.append((p,rep))
            return {'zero_loss':False},'dut_loss'
        worker.point=point
        worker.update=lambda:None
        worker.capacity('dpdk_l2fwd',64)
        case=worker.state['cases']['dpdk_l2fwd/64']
        self.assertTrue(case['complete'])
        self.assertIsNone(case['sustainable_offered_pps'])
        self.assertEqual(sum(p=='capacity-characterization' for p,r in calls),5)


if __name__=='__main__':
    unittest.main()
