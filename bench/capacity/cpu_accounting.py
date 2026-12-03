"""CPU C0 residency from the host's MPERF/TSC perf counters.

Use an aggregate ratio across the fixed CPU budget, as Linux turbostat does
for Busy%, with the nominal-frequency/constant-TSC AMD EPYC testbed. Retain
/proc/stat separately rather than silently mixing the two definitions.
"""
import csv
import math
from pathlib import Path


def residency(path, cores, seconds, timer_hz):
    values={}
    with Path(path).open() as stream:
        for row in csv.reader(stream,delimiter=';'):
            if len(row)<3 or row[2] not in ('msr/mperf/','msr/tsc/'):
                continue
            try:value=float(row[0])
            except ValueError:raise ValueError('CPU residency MSR event was not counted')
            if not math.isfinite(value) or value<=0:raise ValueError('invalid CPU residency counter')
            if row[2] in values:raise ValueError('duplicated aggregate CPU residency event')
            values[row[2]]=value
    if len(values)!=2:raise ValueError('missing CPU residency MSR counters')
    ratio=values['msr/mperf/']/values['msr/tsc/']
    observed_hz=values['msr/tsc/']/(cores*seconds)
    if not 0<=ratio<=1.01:raise ValueError('CPU residency exceeds CPU budget')
    if abs(observed_hz-timer_hz)/timer_hz>.02:raise ValueError('CPU residency TSC interval/frequency mismatch')
    return dict(method='MPERF/TSC C0 residency over fixed DUT budget',
                active_core_equivalents=cores*ratio,
                dut_budget_utilization_pct=100*ratio,
                aggregate_cpu_utilization_pct=cores*100*ratio,
                mperf=values['msr/mperf/'],tsc=values['msr/tsc/'],
                observed_tsc_hz=observed_hz)
