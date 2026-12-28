# SPDX-License-Identifier: BSD-3-Clause
"""A shutdown that takes too long repeats the trial. Any other rejection does not."""
import ast
from pathlib import Path
import types
import unittest

SOURCE = Path(__file__).with_name('run_same_program.py').read_text()


class Censored(RuntimeError):
    pass


def build(outcomes):
    """The real Repeating class over a base whose trials end as listed."""
    class Base:
        def __init__(self):
            self.rows = []

        def point(self):
            outcome = outcomes[len(self.rows)]
            self.rows.append({'evidence_file': outcome} if outcome else {'status': 'valid'})
            if outcome:
                raise Censored(outcome)
            return 'result'

    tree = ast.parse(SOURCE)
    keep = [node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == 'Repeating']
    scope = {'BoundedSeries': Base, 'ATTEMPTS': 4, 'print': lambda *a, **k: None,
             'ndr': types.SimpleNamespace(SourceCensored=Censored, StopRequested=KeyboardInterrupt, now=lambda: ''),
             'time': types.SimpleNamespace(sleep=lambda seconds: None),
             'subprocess': types.SimpleNamespace(check_output=lambda *a, **k: 'now')}
    exec(compile(ast.Module(keep, []), 'run_same_program.py', 'exec'), scope)
    return scope['Repeating']()


class Repeat(unittest.TestCase):
    def test_slow_shutdown_is_repeated_and_recorded(self):
        run = build(['shutdown-rejection.json', None])
        self.assertEqual(run.point(), 'result')
        self.assertEqual(len(run.rows), 2)
        self.assertEqual(run.rows[0]['evidence_file'], 'shutdown-rejection.json')

    def test_attempts_are_bounded(self):
        run = build(['shutdown-rejection.json'] * 5)
        self.assertRaises(Censored, run.point)
        self.assertEqual(len(run.rows), 4)

    def test_other_rejections_are_final(self):
        run = build(['source-rejection.json', None])
        self.assertRaises(Censored, run.point)
        self.assertEqual(len(run.rows), 1)


if __name__ == '__main__':
    unittest.main()
