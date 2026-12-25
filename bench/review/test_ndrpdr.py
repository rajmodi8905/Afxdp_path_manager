import importlib.util
from pathlib import Path
import unittest

SPEC = importlib.util.spec_from_file_location('ndrpdr', Path(__file__).with_name('ndrpdr.py'))
M = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(M)


def point(rate, capacity, loss=0):
    received = min(rate, capacity) - loss
    return dict(correctness_pass=True, generator_rate_pass=True, cleanup_verified=True,
                offered_packets=rate, received_packets=received)


class ThresholdSearch(unittest.TestCase):
    def test_separates_ndr_and_pdr(self):
        callback = lambda rate: point(rate, 1_000_000)
        ndr = M.search(callback, 1_000_000, 20_000_000, 0)
        pdr = M.search(callback, 1_000_000, 20_000_000, 0.1)
        self.assertLessEqual(ndr['passing_pps'], 1_000_000)
        self.assertGreater(ndr['upper_pps'], 1_000_000)
        self.assertLessEqual(ndr['upper_pps'] - ndr['passing_pps'], 10_000)
        self.assertLessEqual(pdr['passing_pps'], 1_000_000 / 0.999)

    def test_never_invents_a_passing_lower_bound(self):
        result = M.search(lambda rate: point(rate, rate, loss=1), 2_000_000, 10_000_000, 0)
        self.assertIsNone(result['passing_pps'])
        self.assertIn('no passing', result['reason'])

    def test_expands_beyond_historical_seed(self):
        result = M.search(lambda rate: point(rate, 8_000_000), 1_000_000, 20_000_000, 0)
        self.assertGreater(result['passing_pps'], 7_900_000)
        self.assertGreater(result['upper_pps'], 8_000_000)

    def test_reaches_the_wire_cap_without_none_arithmetic(self):
        result = M.search(lambda rate: point(rate, rate), 20_000_000, 1_000_000, 0)
        self.assertEqual(result['passing_pps'], 1_000_000)
        self.assertTrue(result['wire_rate_reached'])

    def test_source_ceiling_is_not_a_dut_loss_boundary(self):
        def callback(rate):
            if rate > 3_000_000:
                raise M.SourceCensored('generator under-rate')
            return point(rate, rate)
        result = M.search(callback, 2_000_000, 20_000_000, 0)
        self.assertTrue(result['source_limited'])
        self.assertLessEqual(result['passing_pps'], 3_000_000)
        self.assertGreater(result['upper_pps'], 3_000_000)

    def test_loss_threshold_cannot_bypass_integrity_or_cleanup(self):
        clean = point(1_000_000, 1_000_000)
        for field in ('correctness_pass', 'generator_rate_pass', 'cleanup_verified'):
            changed = dict(clean, **{field: False})
            self.assertFalse(M.loss_pass(changed, 100))
        self.assertFalse(M.loss_pass(dict(clean, received_packets=1_000_001), 100))

class RepeatedSurvey(unittest.TestCase):
    def test_search_does_not_stop_at_a_single_short_failure(self):
        class Fake(M.Campaign):
            def point(self, variant, size, rate, duration, phase, rep):
                capacity = rate - 100 if rep == 1 else 2_000_000
                return {'classification': 'valid', 'result': point(rate, capacity)}

        campaign = Fake.__new__(Fake)
        result = M.search(lambda rate: campaign.survey('native', 64, rate, 0),
                          1_500_000, 3_000_000, 0)
        self.assertGreater(result['passing_pps'], 1_980_000)
        self.assertGreater(result['upper_pps'], 2_000_000)

    def test_censored_trial_is_remeasured(self):
        class Fake(M.Campaign):
            def point(self, variant, size, rate, duration, phase, rep):
                if rep == 1:
                    return {'classification': 'source_censored', 'relative': 'survey/r1'}
                return {'classification': 'valid', 'result': point(rate, rate, loss=0 if rep == 2 else 1)}

        result = Fake.__new__(Fake).survey('native', 64, 3_000_000, 0)
        self.assertFalse(M.loss_pass(result, 0))

    def test_two_agreeing_trials_end_the_survey(self):
        calls = []
        def measure(rep):
            calls.append(rep)
            return point(1_000_000, 1_000_000)
        M.survey_majority(measure, 0)
        self.assertEqual(calls, [1, 2])

    def test_only_censored_trials_leave_rate_unknown(self):
        def measure(rep):
            raise M.SourceCensored('survey')
        with self.assertRaises(M.SourceCensored):
            M.survey_majority(measure, 0)


class ConfirmationSearch(unittest.TestCase):
    def test_source_censoring_retries_original_repeat(self):
        calls = []
        def measure(retry):
            calls.append(retry)
            return {'classification': 'source_censored' if retry == 0 else 'valid'}
        valid, trials = M.confirmation_trial(measure)
        self.assertEqual(calls, [0, 1])
        self.assertEqual(len(trials), 2)
        self.assertEqual(valid['classification'], 'valid')

    def test_single_unlucky_confirmation_repeats_at_same_rate(self):
        class Fake(M.Campaign):
            def point(self, variant, size, rate, duration, phase, rep):
                data = point(rate, rate, loss=int(phase == 'ndr' and rep == 1))
                data['offered_mpps'] = rate / 1e6
                return {'relative': f'{phase}/{rate}/{rep}', 'classification': 'valid', 'result': data}
        result = Fake.__new__(Fake).confirm('native', 64, {'passing_pps': 1_000_000}, 0, 'ndr')
        self.assertEqual(result['rate_pps'], 980_000)
        self.assertEqual([a['passing_trials'] for a in result['attempts']], [4, 5])

    def test_deep_descent_and_long_group_refinement(self):
        class Fake(M.Campaign):
            def point(self, variant, size, rate, duration, phase, rep):
                data = point(rate, 100_000)
                data['offered_mpps'] = rate / 1e6
                return {'relative': f'{phase}/{rate}/{rep}', 'classification': 'valid', 'result': data}
        result = Fake.__new__(Fake).confirm('native', 64, {'passing_pps': 4_000_000}, 0, 'ndr')
        self.assertIsNotNone(result['rate_pps'])
        self.assertLessEqual(result['rate_pps'], 100_000)
        self.assertGreaterEqual(result['rate_pps'], 99_000)
        self.assertEqual(len(result['records']), 5)
        self.assertGreater(result['confirmation_upper_pps'], 100_000)
        self.assertLessEqual(result['confirmation_upper_pps'] - result['rate_pps'], 1000)

    def test_no_false_ndr_when_even_lowest_rate_loses_packets(self):
        class Fake(M.Campaign):
            def point(self, variant, size, rate, duration, phase, rep):
                data = point(rate, rate, loss=1)
                data['offered_mpps'] = rate / 1e6
                return {'relative': f'{phase}/{rate}/{rep}', 'classification': 'valid', 'result': data}
        result = Fake.__new__(Fake).confirm('native', 64, {'passing_pps': 1_000_000}, 0, 'ndr')
        self.assertIsNone(result['rate_pps'])
        self.assertEqual(result['attempts'][-1]['rate_pps'], 1000)

    def test_amendments_cannot_replace_packet_processing_inputs(self):
        with self.assertRaises(ValueError):
            M.effective_hashes({'/runtime': 'old'}, Path('/controller'),
                               [{'target': '/runtime', 'old_sha256': 'old'}])


class TeardownAmendment(unittest.TestCase):
    def test_only_the_exact_disappearance_fix_is_allowed(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            old = Path(directory) / 'old.py'
            new = Path(directory) / 'new.py'
            old.write_text('    except FileNotFoundError:\n        return None\n'
                           '        os.kill(pid, signal.SIGINT)\n')
            new.write_text('    except (FileNotFoundError, ProcessLookupError):\n        return None\n'
                           '        try:\n            os.kill(pid, signal.SIGINT)\n'
                           '        except ProcessLookupError:\n            return\n')
            amendment = {'target': '/harness', 'old_sha256': M.digest(old),
                         'new_sha256': M.digest(new), 'old_source': str(old), 'new_source': str(new)}
            initial = {'/harness': M.digest(old), '/runtime': 'frozen'}
            result = M.teardown_hashes(initial, Path('/harness'), [amendment])
            self.assertEqual(result['/harness'], M.digest(new))
            self.assertEqual(result['/runtime'], 'frozen')
            new.write_text(new.read_text() + 'change_packet_oracle()\n')
            amendment['new_sha256'] = M.digest(new)
            with self.assertRaisesRegex(ValueError, 'changes more'):
                M.teardown_hashes(initial, Path('/harness'), [amendment])
            amendment['target'] = '/runtime'
            with self.assertRaisesRegex(ValueError, 'target or predecessor'):
                M.teardown_hashes(initial, Path('/harness'), [amendment])


if __name__ == '__main__':
    unittest.main()
