"""Selection and low-loss confirmation must not turn screening into final evidence."""
import importlib.util
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'bench/tuning'))
spec=importlib.util.spec_from_file_location('native_size_campaign',ROOT/'bench/tuning/size_campaign.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

def point(loss=0):
    return dict(correctness_pass=True,generator_rate_pass=True,cleanup_verified=True,
                loss_pct=loss,ordering_preserved=True,zero_loss=loss==0)

class NativeSizeTests(unittest.TestCase):
    def test_low_loss_requires_all_gates(self):
        self.assertTrue(m.acceptable(point(.01)))
        self.assertFalse(m.acceptable(point(.011)))
        for key in ('correctness_pass','generator_rate_pass','cleanup_verified','ordering_preserved'):
            p=point();p[key]=False;self.assertFalse(m.acceptable(p))

    def test_screen_rank_requires_both_sizes_and_two_clean_source_runs(self):
        records=[]
        for size in (64,1024):
            for rep in (1,2):
                records.append(dict(profile='baseline',phase='screen',frame_size=size,classification='dut_loss',
                    point=dict(rx_mpps=4,loss_pct=50,cache_misses_per_packet=5,cycles_per_packet=100)))
        self.assertEqual(m.rank(records,['baseline'])[0]['score_mpps'],4)
        self.assertEqual(m.rank(records[:-1],['baseline']),[])
        records[-1]['classification']='generator_censored'
        self.assertEqual(m.rank(records,['baseline']),[])

    def test_backoff_group_keeps_three_repetitions_and_does_not_repeat_passing_profile(self):
        w=object.__new__(m.Campaign);w.profiles={'baseline':{},'candidate':{}}
        w.state=dict(runs=[],confirmations={});w.update=lambda:None;calls=[]
        for profile in w.profiles:
            for size in (64,1024):
                for rep in (1,2):w.state['runs'].append(dict(profile=profile,phase='screen',frame_size=size,
                    classification='dut_loss',point=dict(rx_mpps=4,loss_pct=50,cache_misses_per_packet=5,cycles_per_packet=100)))
        def fake(profile,size,rate,phase,rep,duration):
            calls.append((profile,size,phase,rep))
            p=point(1 if profile=='baseline' and phase=='confirm' else 0)
            r=dict(relative=f'{profile}/{size}/{phase}/{rep}',classification='dut_loss',point=p)
            w.state['runs'].append(r);return r
        w.point=fake;w.confirm('candidate')
        self.assertEqual(len([c for c in calls if c[2]=='confirm-backoff']),12)
        for size in m.SIZES:
            for profile in w.profiles:
                case=w.state['confirmations'][f'{profile}/{size}']
                self.assertEqual(len(case['selected']),3);self.assertTrue(case['low_loss_confirmed'])
            self.assertTrue(all('confirm-backoff' in p for p in w.state['confirmations'][f'baseline/{size}']['selected']))

if __name__=='__main__':unittest.main()
