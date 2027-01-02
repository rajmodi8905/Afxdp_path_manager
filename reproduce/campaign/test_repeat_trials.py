# SPDX-License-Identifier: BSD-3-Clause
"""A shutdown that takes too long repeats the trial. Any other rejection does not."""
import ast
import json
from pathlib import Path
import re
import tempfile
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

    def test_a_manager_fault_is_recognized_in_both_reports_of_it(self):
        """The monitor reports the exit with its status when the fault comes late in the trial."""
        for ending, expected in (('exited during measurement', True), ('exited with status 139', True), ('exited with status 1', False)):
            run = build([])
            scope = type(run).unrelated.__globals__
            fault = 'kernel: lcore-slave-28[1641363]: segfault at 44 ip 0 sp 0 error 6 in onvm_mgr[594668d16000+91f000]'
            scope.update(Path=Path, json=json, re=re, NO_HUGEPAGES='never',
                         subprocess=types.SimpleNamespace(run=lambda *a, **k: types.SimpleNamespace(stdout=fault)))
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory)
                (path / 'raw').mkdir()
                (path / 'point.log').write_text(f'RuntimeError: DUT PID 1641357 {ending}\n')
                (path / 'cleanup-followup.json').write_text('[{"status": "removed"}]')
                (path / 'raw/paper-thread-affinity.json').write_text('{"dut": [{"pid": 1641357, "tid": 1641363}]}')
                run.rows.append({'path': directory})
                self.assertEqual(run.unrelated('now') is not None, expected, ending)

    def test_other_rejections_are_final(self):
        run = build(['source-rejection.json', None])
        self.assertRaises(Censored, run.point)
        self.assertEqual(len(run.rows), 1)


if __name__ == '__main__':
    unittest.main()
