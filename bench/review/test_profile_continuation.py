import unittest

from continue_profiles import second_stage_ready


class ExperimentOrder(unittest.TestCase):
    def test_only_a_validated_four_nf_sweep_can_release_experiment_three(self):
        for status in ('pending', 'qualifying', 'active', 'stopped'):
            self.assertFalse(second_stage_ready({'stages': [{'id': '02', 'status': status, 'completed_cases': 22}]}))
        self.assertFalse(second_stage_ready({'stages': [{'id': '02', 'status': 'measured', 'completed_cases': 2}]}))
        self.assertTrue(second_stage_ready({'stages': [{'id': '02', 'status': 'measured', 'completed_cases': 22}]}))
        with self.assertRaises(ValueError):
            second_stage_ready({'stages': []})


if __name__ == '__main__':
    unittest.main()
