#!/usr/bin/env python3
"""Bottleneck model of Section 4: service demands, core demands and capacity.

    model.py predict POINT_DIR... [--json OUT] [--tex FILE --label native-64]
    model.py t1 POINT_DIR... [--nf native-nf-1] [--w-max 1000] [--w-step 10]

POINT_DIR is a point directory written by bench/paper/run_point.py (one
low-load point, e.g. ndrpdr's latency-0.1 groups at 10% of the confirmed PDR)
of a manager built with the demand counters:

    make -C onvm/onvm_mgr MODE=COMBINED CONFIG_RTE_LIBRTE_MLX5_PMD=n \\
        EXTRA_CFLAGS='-fno-strict-aliasing -DAFXDP_PROFILE_DEMAND'

(EXTRA_CFLAGS replaces the Makefile's own -fno-strict-aliasing, so repeat it.)

What is read from each point directory (missing files only disable a step):
  raw/manager.log            {"demand_profile":true,...} per thread, printed at
                             exit by the profiling build; {"nf_spin":...} (T1)
  point.json                 received_packets, duration_seconds, rx_mpps,
  (or measurement-summary.json)  variant, frame_size, model_perturbation
  raw/paper-cpu-stat-snapshots.json  per-CPU /proc/stat before/after the
                             measured window (capacity mode)
  raw/capacity-resource-plan.json    queue IRQ -> CPU placement (irq_plan)
  raw/paper-thread-affinity.json     measured tid -> CPU affinity

Busy-polling stages (manager RX/TX, ONVM-compat RX/TX, native NFs). A thread's
counters cover its whole lifetime: TSC cycles of loop iterations that moved
packets ("busy"), of iterations that only reaped TX completions or refilled
the Fill ring ("aux"), the iteration counts and the packets moved. Its demand
per pipeline packet is

    D_i = (busy [+ aux] cycles - counted iterations * probe) / f_TSC / N

where probe is the measured cost of one instrumentation step and N the
packets that entered the pipeline (the RX threads' count; a TX thread that
moves every packet once per NF therefore gets visits_per_packet > 1). This is
the demand at low load, where an iteration moves ~1 packet and pays the whole
per-iteration polling cost; at saturation that cost is shared by a batch.
d_lower_ns subtracts the mean cost of an empty iteration from every counted
iteration instead, a lower bound for the saturated demand; capacities are
reported for both (x_mpps from D_i, x_upper_mpps from d_lower_ns).

Kernel stages (NIC hard/soft IRQ, XDP redirect, TX completion) run in softirq
context on the queue's interrupt CPU, invisible to user-space counters. They
are measured by subtraction from per-CPU /proc/stat time on each IRQ CPU (from
capacity-resource-plan.json, or --irq-cpu). On a CPU without an instrumented
polling thread all non-idle time counts (irq, softirq, ksoftirqd's system
time, other threads), minus the CPU time of instrumented background threads
(the manager control thread); on a CPU with a polling thread only the irq and
softirq fields count (ksoftirqd time is then missed). With points at two or
more distinct rates, utilization u = a + D_K * pps is fitted: the slope is
D_K and the intercept a the background load. With a single rate D_K = u/pps
(an upper bound: background is charged to packets). --kernel-demand CPU=NS
and --background CPU=FRACTION give these explicitly instead.

Stages without counters (the unmodified ONVM NF processes, the KNI kernel
thread) can be added with --stage NAME@CPU=NS; --kernel-cpu CPU estimates a
kernel-only CPU (e.g. KNI's) like an IRQ CPU.

Core c with background utilization U_c (manager thread, intercept a) and
demand D_c = sum of its stages supports X_c = (1 - U_c) / D_c. The predicted
capacity is X* = min_c X_c on the bottleneck CPU; x_next_mpps is the
next-largest core's X_c, the bound (P4) on what moving the bottleneck stage
away can reach. --overload DIR... compares X* with the highest delivered rate
of overload points.

t1 predicts test T1 (native NF spins W ns per packet) from W=0 points:
X*(W) = min(X_others, (1 - U_nf) / (D_nfcore + W)), knee
W* = (1 - U_nf) / X_others - D_nfcore. Low-load points with W > 0 among the
inputs check that the spin added W to the NF's measured demand; --overload
points with recorded W give the observed ceiling per W.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

SCHEMA = 'xpm-bottleneck-model/1'
RX_ROLES = ('rx', 'compat-rx')
CLK_TCK = 100  # USER_HZ of /proc/stat on Linux/x86_64


class ModelError(RuntimeError):
    pass


# ----------------------------------------------------------------- reading

def manager_records(text):
    """JSON object lines of a manager log; other lines are ignored."""
    records = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith('{'):
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            records.append(value)
    return records


def read_json(path):
    return json.loads(Path(path).read_text()) if Path(path).exists() else None


def cpu_set(text):
    cpus = set()
    for part in str(text).split(','):
        part = part.strip()
        if part:
            low, _, high = part.partition('-')
            cpus.update(range(int(low), int(high or low) + 1))
    return cpus


def spin_of(summary, records):
    """W (ns) of a point: point.json evidence first, then the manager record."""
    perturbation = (summary or {}).get('model_perturbation') or {}
    if 'nf_spin_ns' in perturbation:
        return int(perturbation['nf_spin_ns'])
    for record in records:
        if record.get('nf_spin'):
            return int(record.get('spin_ns', 0)) if record.get('active') else 0
    return 0


def load_point(directory):
    directory = Path(directory)
    raw = directory / 'raw'
    log = raw / 'manager.log'
    records = manager_records(log.read_text(errors='replace')) if log.exists() else []
    summary = read_json(directory / 'point.json') or read_json(directory / 'measurement-summary.json') or {}
    plan = read_json(raw / 'capacity-resource-plan.json') or {}
    irq_cpus = {int(queue['cpu']) for queues in plan.get('irq_plan', {}).values()
                for queue in queues.values()}
    affinity = {}
    for entry in (read_json(raw / 'paper-thread-affinity.json') or {}).get('dut', []):
        measured = entry.get('measured') or []
        if len(measured) == 1:
            affinity[int(entry['tid'])] = int(measured[0])
    return dict(
        directory=str(directory),
        threads=[r for r in records if r.get('demand_profile') is True],
        profile=next((r for r in records if r.get('demand_profile_summary')), None),
        spin_ns=spin_of(summary, records),
        summary=summary,
        cpu_stat=read_json(raw / 'paper-cpu-stat-snapshots.json'),
        irq_cpus=irq_cpus,
        dut_cpus=cpu_set(plan['dut_cpus']) if plan.get('dut_cpus') else set(),
        affinity=affinity,
    )


# ------------------------------------------------------------ user stages

def thread_cpu(record, affinity):
    tid = record.get('tid')
    if tid in affinity:
        return affinity[tid]
    if record.get('cpu_observed', -1) >= 0:
        return int(record['cpu_observed'])
    return int(record['cpu_planned'])


def reference_packets(threads):
    """Packets that entered the pipeline: the RX threads' count."""
    polling = [t for t in threads if t.get('kind') == 'polling']
    rx = [t['packets'] for t in polling if t.get('role') in RX_ROLES]
    return max(rx or [t['packets'] for t in polling] or [0])


def thread_demand(record, packets, include_aux=True):
    """Per-packet demand (ns) of one polling thread over `packets` packets."""
    hz = record.get('tsc_hz_measured') or record['tsc_hz']
    busy, aux = record['busy_cycles'], record['aux_cycles']
    busy_it, aux_it = record['busy_iterations'], record['aux_iterations']
    cycles = busy + (aux if include_aux else 0)
    counted = busy_it + (aux_it if include_aux else 0)
    idle_it = record['iterations'] - busy_it - aux_it
    idle_cycles = record['total_cycles'] - busy - aux
    probe = record.get('probe_cycles', 0)
    empty = idle_cycles / idle_it if idle_it > 0 else probe
    scale = 1e9 / hz / packets
    return dict(
        d_ns=max(0.0, cycles - counted * probe) * scale,
        d_lower_ns=max(0.0, cycles - counted * max(empty, probe)) * scale,
        d_raw_ns=cycles * scale,
        d_busy_only_ns=max(0.0, busy - busy_it * probe) * scale,
        empty_iteration_ns=empty * 1e9 / hz,
        packets_per_busy_iteration=record['packets'] / busy_it if busy_it else None,
        visits_per_packet=record['packets'] / packets,
        utilization=(record['thread_cpu_ns'] / record['wall_ns']) if record.get('wall_ns') else None,
    )


def user_stages(points, include_aux=True, normalizer='pipeline', warnings=None):
    """Pool every polling thread over the points (weighted by packets)."""
    warnings = [] if warnings is None else warnings
    pooled = defaultdict(lambda: dict(weight=0.0, sums=Counter(), cpus=Counter(), points=[], role=None))
    background = defaultdict(list)
    for point in points:
        threads = point['threads']
        if not threads:
            warnings.append(f"{point['directory']}: no demand_profile records (release build?)")
            continue
        if any(t.get('busy_poll') is False for t in threads):
            raise ModelError(f"{point['directory']}: counters from poll() mode are not demands")
        n_ref = reference_packets(threads)
        if n_ref <= 0:
            warnings.append(f"{point['directory']}: no packets moved; point ignored")
            continue
        point['reference_packets'] = n_ref
        for record in threads:
            cpu = thread_cpu(record, point['affinity'])
            if record.get('kind') == 'background':
                if record.get('wall_ns'):
                    background[record['thread']].append((cpu, record['thread_cpu_ns'] / record['wall_ns']))
                continue
            if not record.get('finished', True):
                warnings.append(f"{point['directory']}: {record['thread']} did not finish; skipped")
                continue
            n = record['packets'] if normalizer == 'own' else n_ref
            if n <= 0:
                continue
            demand = thread_demand(record, n, include_aux)
            entry = pooled[record['thread']]
            entry['role'] = record.get('role')
            entry['cpus'][cpu] += 1
            entry['weight'] += n
            for key in ('d_ns', 'd_lower_ns', 'd_raw_ns', 'd_busy_only_ns', 'visits_per_packet'):
                entry['sums'][key] += demand[key] * n
            entry['points'].append(dict(directory=point['directory'], cpu=cpu, packets=record['packets'],
                                        reference_packets=n_ref, spin_ns=point['spin_ns'], **demand))
    stages = []
    for name, entry in sorted(pooled.items()):
        cpu, seen = entry['cpus'].most_common(1)[0]
        if seen != sum(entry['cpus'].values()):
            warnings.append(f'{name}: ran on CPUs {dict(entry["cpus"])}; using CPU {cpu}')
        values = {key: entry['sums'][key] / entry['weight'] for key in entry['sums']}
        stages.append(dict(name=name, kind='polling', role=entry['role'], cpu=cpu, **values,
                           points=entry['points']))
    bg = {}
    for name, samples in background.items():
        cpu = Counter(c for c, _ in samples).most_common(1)[0][0]
        bg[name] = dict(cpu=cpu, utilization=sum(u for _, u in samples) / len(samples))
    return stages, bg


# ---------------------------------------------------------- kernel stages

def cpu_utilization(cpu_stat, cpu, irq_only, clk_tck=CLK_TCK):
    """Fraction of `cpu` busy over the snapshot window (/proc/stat fields)."""
    before, after = cpu_stat['before'][str(cpu)], cpu_stat['after'][str(cpu)]
    delta = [max(0, b - a) for a, b in zip(before, after)]
    # user nice system idle iowait irq softirq steal
    busy = delta[5] + delta[6] if irq_only else sum(delta) - delta[3] - delta[4]
    return busy / clk_tck / cpu_stat['duration_seconds']


def fit_line(xs, ys):
    """Least-squares y = a + b x."""
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    return my - b * mx, b


def kernel_stages(points, cpus, polling_cpus, background, given=None, given_background=None,
                  clk_tck=CLK_TCK, warnings=None):
    """Kernel demand (ns per packet) and background load of each kernel CPU."""
    warnings = [] if warnings is None else warnings
    given, given_background = given or {}, given_background or {}
    stages = []
    for cpu in sorted(cpus):
        bg_threads = sum(b['utilization'] for b in background.values() if b['cpu'] == cpu)
        if cpu in given:
            stages.append(dict(name=f'kernel@{cpu}', kind='kernel', cpu=cpu, d_ns=given[cpu],
                               d_lower_ns=given[cpu], method='given',
                               background_utilization=given_background.get(cpu, 0.0)))
            continue
        irq_only = cpu in polling_cpus
        samples = []
        for point in points:
            stat, summary = point['cpu_stat'], point['summary']
            if not stat or str(cpu) not in stat.get('before', {}):
                continue
            pps = summary.get('received_packets', 0) / summary.get('duration_seconds', 0) \
                if summary.get('duration_seconds') else 0
            if pps <= 0:
                continue
            u = cpu_utilization(stat, cpu, irq_only, clk_tck)
            if not irq_only:
                u = max(0.0, u - bg_threads)  # instrumented background threads
            samples.append((pps, u))
        if not samples:
            warnings.append(f'CPU {cpu}: no per-CPU /proc/stat data; kernel demand unknown '
                            '(give --kernel-demand CPU=NS)')
            continue
        rates = [p for p, _ in samples]
        if len(samples) >= 2 and max(rates) > 1.1 * min(rates):
            a, b = fit_line(rates, [u for _, u in samples])
            method = 'fit'
            if b < 0:
                warnings.append(f'CPU {cpu}: kernel time does not grow with rate; demand set to 0')
                b, a = 0.0, sum(u for _, u in samples) / len(samples)
            a = max(0.0, a)
        else:
            b = sum(u / p for p, u in samples) / len(samples)
            a, method = 0.0, 'single-rate'
            warnings.append(f'CPU {cpu}: one offered rate; kernel demand includes its background load '
                            '(measure two low rates for the fit)')
        stages.append(dict(name=f'kernel@{cpu}', kind='kernel', cpu=cpu, d_ns=b * 1e9, d_lower_ns=b * 1e9,
                           method=method, irq_and_softirq_only=irq_only,
                           background_utilization=given_background.get(cpu, a),
                           samples=[dict(pps=p, utilization=u) for p, u in samples]))
    return stages


# --------------------------------------------------------------- the model

def cores_of(stages, background, kernel_background):
    cores = defaultdict(lambda: dict(stages=[], d_ns=0.0, d_lower_ns=0.0, background_utilization=0.0))
    for stage in stages:
        core = cores[stage['cpu']]
        core['stages'].append(stage['name'])
        core['d_ns'] += stage['d_ns']
        core['d_lower_ns'] += stage.get('d_lower_ns', stage['d_ns'])
    for name, entry in background.items():
        cores[entry['cpu']]['background_utilization'] += entry['utilization']
        cores[entry['cpu']]['stages'].append(name + ' (background)')
    for cpu, value in kernel_background.items():
        cores[cpu]['background_utilization'] += value
    table = []
    for cpu, core in sorted(cores.items()):
        free = max(0.0, 1.0 - core['background_utilization'])
        core.update(cpu=cpu,
                    x_mpps=free / core['d_ns'] * 1e3 if core['d_ns'] > 0 else math.inf,
                    x_upper_mpps=free / core['d_lower_ns'] * 1e3 if core['d_lower_ns'] > 0 else math.inf)
        table.append(core)
    return table


def bottleneck(cores):
    ranked = sorted((c for c in cores if math.isfinite(c['x_mpps'])), key=lambda c: c['x_mpps'])
    if not ranked:
        raise ModelError('no core has a positive demand')
    first = ranked[0]
    nxt = ranked[1] if len(ranked) > 1 else None
    return dict(cpu=first['cpu'], d_ns=first['d_ns'], background_utilization=first['background_utilization'],
                x_star_mpps=first['x_mpps'],
                x_star_upper_mpps=min(c['x_upper_mpps'] for c in cores),
                next_cpu=nxt['cpu'] if nxt else None, x_next_mpps=nxt['x_mpps'] if nxt else None)


def parse_cpu_values(values, what):
    """['23=41.5', ...] -> {23: 41.5}."""
    result = {}
    for value in values or []:
        match = re.fullmatch(r'(\d+)=([0-9]+(?:\.[0-9]*)?)', value)
        if not match:
            raise ModelError(f'malformed {what}: {value} (want CPU=NUMBER)')
        result[int(match.group(1))] = float(match.group(2))
    return result


def parse_stages(values):
    """['onvm-nf-1@30=45', ...] -> {('onvm-nf-1', 30): 45.0}."""
    result = {}
    for value in values or []:
        match = re.fullmatch(r'([^@=]+)@(\d+)=([0-9]+(?:\.[0-9]*)?)', value)
        if not match:
            raise ModelError(f'malformed --stage: {value} (want NAME@CPU=NS)')
        result[(match.group(1), int(match.group(2)))] = float(match.group(3))
    return result


def predict(points, include_aux=True, normalizer='pipeline', irq_cpus=None, kernel_cpus=None,
            kernel_demand=None, background=None, extra_stages=None, clk_tck=CLK_TCK):
    warnings = []
    stages, bg_threads = user_stages(points, include_aux, normalizer, warnings)
    if not stages:
        raise ModelError('no demand counters in the given points (profiling build needed)')
    polling_cpus = {s['cpu'] for s in stages}
    irq = set(irq_cpus or ()) or set().union(*(p['irq_cpus'] for p in points))
    if not irq:
        warnings.append('no IRQ placement found (capacity-resource-plan.json); kernel stages not modelled')
    kernel_set = irq | set(kernel_cpus or ()) | set(kernel_demand or {})
    kstages = kernel_stages(points, kernel_set, polling_cpus, bg_threads, kernel_demand, background,
                            clk_tck, warnings)
    given = [dict(name=name, kind='given', cpu=cpu, d_ns=ns, d_lower_ns=ns)
             for (name, cpu), ns in (extra_stages or {}).items()]
    all_stages = stages + kstages + given
    kernel_bg = {s['cpu']: s['background_utilization'] for s in kstages}
    for cpu, value in (background or {}).items():
        kernel_bg.setdefault(cpu, value)
    cores = cores_of(all_stages, bg_threads, kernel_bg)
    variants = {p['summary'].get('variant') for p in points}
    if variants & {'zero_copy_ipc_o2a', 'combined_manager_onvm_only'} and not given:
        warnings.append('ONVM NF processes have no counters; add their demand with --stage NAME@CPU=NS '
                        'or the prediction assumes they are not the bottleneck')
    dut = set().union(*(p['dut_cpus'] for p in points))
    idle = sorted(dut - {c['cpu'] for c in cores})
    if idle:
        warnings.append(f'DUT CPUs without a modelled stage: {idle}')
    return dict(schema=SCHEMA,
                points=[dict(directory=p['directory'], variant=p['summary'].get('variant'),
                             frame_size=p['summary'].get('frame_size'), spin_ns=p['spin_ns'],
                             received_packets=p['summary'].get('received_packets'),
                             rx_mpps=p['summary'].get('rx_mpps'),
                             reference_packets=p.get('reference_packets')) for p in points],
                options=dict(include_aux=include_aux, normalizer=normalizer, clk_tck=clk_tck),
                stages=all_stages, background_threads=bg_threads, cores=cores,
                bottleneck=bottleneck(cores), warnings=warnings)


def overload_ceilings(directories):
    """Highest delivered rate per T1 spin W among overload points."""
    ceilings = {}
    for directory in directories or []:
        point = load_point(directory)
        rate = point['summary'].get('rx_mpps')
        if rate is None:
            continue
        w = point['spin_ns']
        ceilings[w] = max(ceilings.get(w, 0.0), rate)
    return ceilings


def t1_predict(model, nf, w_ns):
    """X*(W) (Mpps) and its bottleneck CPU when stage `nf` does W more ns per packet."""
    stage = next((s for s in model['stages'] if s['name'] == nf), None)
    if stage is None:
        raise ModelError(f'no stage {nf}; have {[s["name"] for s in model["stages"]]}')
    result = {}
    for key, demand in (('x_mpps', 'd_ns'), ('x_upper_mpps', 'd_lower_ns')):
        best = (math.inf, None)
        for core in model['cores']:
            if core['cpu'] == stage['cpu']:
                free = max(0.0, 1.0 - core['background_utilization'])
                total = core[demand] + w_ns
                x = free / total * 1e3 if total > 0 else math.inf
            else:
                x = core[key]
            if x < best[0]:
                best = (x, core['cpu'])
        result[key] = best
    return dict(w_ns=w_ns, x_star_mpps=result['x_mpps'][0], bottleneck_cpu=result['x_mpps'][1],
                x_star_upper_mpps=result['x_upper_mpps'][0])


def t1_curve(model, nf, w_max=1000.0, w_step=10.0):
    """Knee W* and the curve X*(W) for test T1, from the W=0 model."""
    stage = next((s for s in model['stages'] if s['name'] == nf), None)
    if stage is None:
        raise ModelError(f'no stage {nf}; have {[s["name"] for s in model["stages"]]}')
    target = next(c for c in model['cores'] if c['cpu'] == stage['cpu'])
    others = [c for c in model['cores'] if c['cpu'] != stage['cpu']]
    free = max(0.0, 1.0 - target['background_utilization'])
    x_others = min((c['x_mpps'] for c in others), default=math.inf)
    x_others_upper = min((c['x_upper_mpps'] for c in others), default=math.inf)
    knee = free * 1e3 / x_others - target['d_ns'] if math.isfinite(x_others) else math.inf
    knee_upper = (free * 1e3 / x_others_upper - target['d_lower_ns']
                  if math.isfinite(x_others_upper) else math.inf)
    steps = int(math.floor(w_max / w_step + 1e-9)) if w_step > 0 else 0
    curve = [t1_predict(model, nf, i * w_step) for i in range(steps + 1)]
    return dict(nf=nf, nf_cpu=stage['cpu'], d_nf_core_ns=target['d_ns'], x_others_mpps=x_others,
                knee_w_ns=max(0.0, knee), knee_upper_w_ns=max(0.0, knee_upper),
                nf_already_bottleneck=knee <= 0, curve=curve)


def spin_check(model, spin_points, nf, include_aux=True, normalizer='pipeline'):
    """Did the spin add W to the NF's measured low-load demand?"""
    if not spin_points:
        return []
    base = next(s for s in model['stages'] if s['name'] == nf)['d_ns']
    stages, _ = user_stages(spin_points, include_aux, normalizer, [])
    stage = next((s for s in stages if s['name'] == nf), None)
    if stage is None:
        return []
    return [dict(directory=p['directory'], spin_ns=p['spin_ns'], measured_ns=p['d_ns'],
                 added_ns=p['d_ns'] - base, error_ns=p['d_ns'] - base - p['spin_ns'])
            for p in stage['points']]


def compare(predicted, observed):
    if not observed:
        return None
    return dict(observed_mpps=observed, predicted_mpps=predicted,
                ratio=observed / predicted if predicted and math.isfinite(predicted) else None)


# ---------------------------------------------------------------- output

def tex_merge(path, values, script='paper/analysis/model.py'):
    path = Path(path)
    keys = {}
    if path.exists():
        for line in path.read_text().splitlines():
            match = re.match(r'\\expandafter\\def\\csname res@(.+?)\\endcsname\{(.*)\}$', line)
            if match:
                keys[match.group(1)] = match.group(2)
    keys.update(values)
    lines = [f'% Generated by {script}; do not edit.']
    lines += [f'\\expandafter\\def\\csname res@{k}\\endcsname{{{v}}}' for k, v in sorted(keys.items())]
    path.write_text('\n'.join(lines) + '\n')


def jsonable(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    return value


def report(model, stream=None):
    stream = stream or sys.stdout
    b = model['bottleneck']
    print('stage                  cpu   D (ns)  D_low (ns)  visits', file=stream)
    for s in model['stages']:
        visits = s.get('visits_per_packet')
        print(f"{s['name']:<22} {s['cpu']:>3} {s['d_ns']:>8.1f} {s.get('d_lower_ns', s['d_ns']):>11.1f}"
              f"  {'' if visits is None else f'{visits:.2f}'}", file=stream)
    print('\ncpu   D_c (ns)  background  X_c (Mpps)  stages', file=stream)
    for c in model['cores']:
        print(f"{c['cpu']:>3} {c['d_ns']:>10.1f} {c['background_utilization']:>11.3f} "
              f"{c['x_mpps']:>11.3f}  {', '.join(c['stages'])}", file=stream)
    print(f"\nbottleneck: CPU {b['cpu']}  D_c={b['d_ns']:.1f} ns  X*={b['x_star_mpps']:.3f} Mpps "
          f"(<= {b['x_star_upper_mpps']:.3f} with saturated batching)", file=stream)
    if b['next_cpu'] is not None:
        print(f"next: CPU {b['next_cpu']}  X={b['x_next_mpps']:.3f} Mpps (P4 bound)", file=stream)
    for warning in model['warnings']:
        print('warning:', warning, file=stream)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('mode', choices=('predict', 't1'))
    parser.add_argument('points', nargs='+', type=Path, help='low-load point directories')
    parser.add_argument('--json', type=Path, help='write the model as JSON')
    parser.add_argument('--iterations', choices=('busy+aux', 'busy'), default='busy+aux',
                        help='iterations whose cycles count as demand (default busy+aux)')
    parser.add_argument('--normalizer', choices=('pipeline', 'own'), default='pipeline',
                        help='divide by packets entering the pipeline (default) or by each thread\'s own')
    parser.add_argument('--irq-cpu', type=int, action='append', help='IRQ CPU (default: from the plan)')
    parser.add_argument('--kernel-cpu', type=int, action='append', help='extra kernel-only CPU to estimate')
    parser.add_argument('--kernel-demand', action='append', metavar='CPU=NS',
                        help='kernel demand measured otherwise (ns per packet)')
    parser.add_argument('--background', action='append', metavar='CPU=FRACTION',
                        help='background utilization of a CPU')
    parser.add_argument('--stage', action='append', metavar='NAME@CPU=NS', help='stage without counters')
    parser.add_argument('--clk-tck', type=int, default=CLK_TCK, help='USER_HZ of /proc/stat (default 100)')
    parser.add_argument('--overload', nargs='+', type=Path, help='overload point directories to compare')
    parser.add_argument('--nf', default='native-nf-1', help='t1: the spinning NF stage')
    parser.add_argument('--w-max', type=float, default=1000.0)
    parser.add_argument('--w-step', type=float, default=10.0)
    parser.add_argument('--tex', type=Path, help='merge \\res keys into this generated .tex file')
    parser.add_argument('--label', help='key suffix for --tex, e.g. native-64')
    args = parser.parse_args(argv)
    try:
        kernel_demand = parse_cpu_values(args.kernel_demand, '--kernel-demand')
        background = parse_cpu_values(args.background, '--background')
        extra = parse_stages(args.stage)
        include_aux = args.iterations == 'busy+aux'
        points = [load_point(p) for p in args.points]
        base = [p for p in points if p['spin_ns'] == 0] if args.mode == 't1' else points
        if not base:
            raise ModelError('t1 needs at least one W=0 point')
        model = predict(base, include_aux, args.normalizer, args.irq_cpu, args.kernel_cpu,
                        kernel_demand, background, extra, args.clk_tck)
        ceilings = overload_ceilings(args.overload)
        if args.mode == 't1':
            model['t1'] = t1_curve(model, args.nf, args.w_max, args.w_step)
            model['t1']['spin_check'] = spin_check(model, [p for p in points if p['spin_ns'] > 0],
                                                   args.nf, include_aux, args.normalizer)
            model['t1']['observed'] = [
                dict(w_ns=w, **compare(t1_predict(model, args.nf, w)['x_star_mpps'], observed))
                for w, observed in sorted(ceilings.items())]
        elif ceilings:
            model['overload'] = compare(model['bottleneck']['x_star_mpps'], max(ceilings.values()))
    except ModelError as error:
        parser.error(str(error))
    report(model)
    if args.mode == 't1':
        t1 = model['t1']
        print(f"\nT1: {t1['nf']} on CPU {t1['nf_cpu']} (D={t1['d_nf_core_ns']:.1f} ns); knee W*="
              f"{t1['knee_w_ns']:.1f} ns (<= {t1['knee_upper_w_ns']:.1f}); "
              f"beyond it X* = 1/(D+W)")
        for row in t1['spin_check']:
            print(f"  spin check {row['spin_ns']} ns: measured +{row['added_ns']:.1f} ns "
                  f"(error {row['error_ns']:+.1f})")
        for row in t1['observed']:
            print(f"  W={row['w_ns']:.0f}: observed {row['observed_mpps']:.3f} vs predicted "
                  f"{row['predicted_mpps']:.3f} Mpps")
    if args.json:
        args.json.write_text(json.dumps(jsonable(model), indent=2, sort_keys=True) + '\n')
    if args.tex:
        if not args.label:
            parser.error('--tex needs --label')
        b = model['bottleneck']
        values = {f'model-core-{args.label}': f"CPU~{b['cpu']}",
                  f'model-dc-{args.label}': f"{b['d_ns']:.1f}",
                  f'model-pred-{args.label}': f"{b['x_star_mpps']:.2f}"}
        if model.get('overload'):
            values[f'model-peak-{args.label}'] = f"{model['overload']['observed_mpps']:.2f}"
        tex_merge(args.tex, values)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
