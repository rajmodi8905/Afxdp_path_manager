"""Apply the deadline guard to the same bounded survey algorithm."""
import importlib.util
import os
from pathlib import Path
import time

spec = importlib.util.spec_from_file_location('compact_base_search', Path(__file__).with_name('compact-search.py'))
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)


def check_deadline():
    deadline = os.environ.get('COMPACT_DEADLINE')
    if deadline and time.time() >= float(deadline) - 120:
        raise RuntimeError('Acquisition deadline reached before starting a new point')


def search(measure, seed, maximum, threshold, **options):
    def guarded(rate):
        check_deadline()
        return measure(rate)
    return base.search(guarded, seed, maximum, threshold, **options)
