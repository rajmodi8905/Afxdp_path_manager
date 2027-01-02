#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Repeat the 25 December adapter session under the same acquisition rules.

That session used run_e2.py for 64, 128 and 1024 B and the bounded search in
compact-e2.py for 1518 B. This wrapper applies the same split, so a new session
differs from it only in its date, its randomized order, and the automatic
repetition of trials that crashed the OpenNetVM manager or could not start.
"""
import importlib.util
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


compact = load('compact_e2', HERE / 'compact-e2.py')   # also censors collector-window errors
deadline = load('compact_deadline', HERE / 'compact-search-deadline.py')
e2 = compact.e2
sys.path.insert(0, str(HERE))
from crash_retry import record_interrupted, record_unstarted, repeat_after_crash
FULL_SEARCH = e2.Comparison


class Session(compact.CompactComparison):
    def __init__(self, args):
        super().__init__(args)
        # A resumed session first records the trial that stopped it.
        if self.state.get('current') and not record_interrupted(self.base, self.state):
            record_unstarted(self.base, self.state, self.restore_check)

    def point(self, *args, **kwargs):
        deadline.check_deadline()
        return repeat_after_crash(self, lambda: super(Session, self).point(*args, **kwargs))

    def run_size(self, size, plans):
        if size == 1518:
            return super().run_size(size, plans)
        return FULL_SEARCH.run_size(self, size, plans)


if __name__ == '__main__':
    e2.Comparison = Session
    e2.main()
