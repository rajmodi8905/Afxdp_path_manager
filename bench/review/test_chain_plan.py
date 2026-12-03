import unittest

from chain_plan import DUT_CPUS, GEN_CPUS, all_plans, counts, plan


class ChainPlans(unittest.TestCase):
    def test_complete_lengths_and_no_duplicate_case(self):
        plans = all_plans()
        self.assertEqual(len(plans), 23)
        self.assertEqual(len({(p['kind'], p['length']) for p in plans}), 23)
        for p in plans:
            self.assertEqual(p['native_nfs'] + p['onvm_nfs'], p['length'])
            roles = list(p['active_roles'].values())
            self.assertEqual(len(roles), len(set(roles)))
            self.assertLessEqual(set(roles), DUT_CPUS)
            self.assertFalse(set(roles) & GEN_CPUS)

    def test_mixed_requires_two_domains(self):
        with self.assertRaises(ValueError):
            counts('mixed-o2a', 1)
        self.assertEqual(counts('mixed-o2a', 7), (3, 4))
        for kind, length in [('native', 0), ('onvm', 9), ('unknown', 2)]:
            with self.assertRaises(ValueError):
                counts(kind, length)

    def test_native_single_stage_keeps_integrated_architecture_explicit(self):
        p = plan('native', 1)
        self.assertEqual(p['active_roles']['native-rx'], 24)
        self.assertNotIn('native-nf-1', p['active_roles'])
        self.assertNotIn('native-tx', p['active_roles'])
        self.assertIn('inside RX', p['placement_note'])


if __name__ == '__main__':
    unittest.main()
