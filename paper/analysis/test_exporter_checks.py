"""Synthetic tests for build and load identity in the paper exporter."""

import json
import tempfile
from pathlib import Path

import make_paper_data as m

EXE = [{'path': '/b/onvm_mgr_combined', 'pid': 1, 'sha256': 'aa'}, {'path': '/b/bridge', 'pid': 2, 'sha256': 'bb'}]

def meta(copy_flag, exe=EXE, gen='g1', extra=None):
    env = {'BENCH_CONFIG': '/c/paired.env', 'BENCH_OFFERED_PPS': '123', 'BENCH_OUTPUT_DIR': '/x'}
    if copy_flag: env['BENCH_CROSSING_COPY'] = '1'
    env.update(extra or {})
    return {'running_dut_executables': exe, 'generator_binary_sha256': gen,
            'configuration': {'BENCH_QUEUE_COUNT': '1'}, 'environment_overrides': env}

def stage(root, name, copy_flag, handoff):
    s = root / name
    s.mkdir()
    records = [f'points/run-{rep}' for rep in range(1, 6)]
    cases = {'mixed/64': {'pdr': {'rate_pps': 123, 'records': records}}}
    (s / 'campaign-status.json').write_text(json.dumps({'cases': cases}))
    man = {'protocol': {'crossing_handoff': handoff}, 'sha256': {'generator': 'g1'}}
    (s / 'acquisition-manifest.json').write_text(json.dumps(man))
    for rel in m.campaign_relatives(s):
        (s / rel).mkdir(parents=True)
        (s / rel / 'metadata.json').write_text(json.dumps(meta(copy_flag)))
    return s

def expect_fail(fn, *a):
    try:
        fn(*a)
    except SystemExit as exc:
        return str(exc)
    raise AssertionError('check passed but should have failed')

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    c, z = stage(root, 'e1', True, 'copy'), stage(root, 'e1z', False, 'zero-copy')
    m.same_build(c, z); print('same_build: identical -> pass')
    rel = m.campaign_relatives(z)[3]
    bad = meta(False, exe=[dict(EXE[0], sha256='zz'), EXE[1]])
    (z / rel / 'metadata.json').write_text(json.dumps(bad))
    print('same_build: other manager sha ->', expect_fail(m.same_build, c, z)[:70])
    (z / rel / 'metadata.json').write_text(json.dumps(meta(True)))
    print('same_build: copy flag in zero run ->', expect_fail(m.same_build, c, z)[:70])
    (z / rel / 'metadata.json').write_text(json.dumps(meta(False, extra={'BENCH_PAIRED_IRQ_CPU': '24'})))
    print('same_build: other IRQ CPU ->', expect_fail(m.same_build, c, z)[:70])
    (z / rel / 'metadata.json').write_text(json.dumps(meta(False)))
    man = json.loads((z / 'acquisition-manifest.json').read_text())
    k = next(iter(man['sha256'])); man['sha256'][k] = 'changed'
    (z / 'acquisition-manifest.json').write_text(json.dumps(man))
    print('same_build: other input hash ->', expect_fail(m.same_build, c, z)[:70])

    # same_epoch
    def mstage(name, gen='g', mgr='m', git='91f0da2'):
        s = root / name; s.mkdir()
        sha = {f'/r/{name}/inputs/{n}': v for n, v in (('bench_capacitygen', gen), ('matched.env', 'e'),
               ('onvm_mgr_combined', mgr), ('af_xdp_kern.o', 'k'))}
        (s / 'acquisition-manifest.json').write_text(json.dumps({'protocol': {'git_sha': git, 'implementation_root': '/e'}, 'sha256': sha}))
        return s
    a, b, d = mstage('xpm'), mstage('fixed'), mstage('old')
    m.same_epoch([a, b, d]); print('same_epoch: identical -> pass')
    print('same_epoch: other generator ->', expect_fail(m.same_epoch, [a, b, mstage('old2', gen='g2')])[:70])
    print('same_epoch: other build ->', expect_fail(m.same_epoch, [a, mstage('fixed2', git='033c600'), d])[:70])

    # common_load
    cl = root / 'e1c'; cl.mkdir()
    rows = []
    for rep in range(1, 6):
        for size in (64, 1024):
            for mode in ('zero', 'copy'):
                name = f'{mode}-{size}-r{rep}'
                p = cl / name; p.mkdir()
                (p / 'metadata.json').write_text(json.dumps(meta(mode == 'copy')))
                (p / 'measurement-summary.json').write_text(json.dumps({
                    'offered_mpps': 1.2, 'rx_mpps': 1.2, 'loss_pct': 0.0, 'correctness_pass': True, 'errors': [],
                    'repetition': 1, 'cycles_per_packet': 9000 if mode == 'copy' else 8000,
                    'cache_misses_per_packet': 30 if mode == 'copy' else 20, 'active_core_equivalents': 8.9,
                    'latency_p50_us': 40.0, 'latency_p99_us': 80.0 if mode == 'copy' else 60.0}))
                rows.append([name, mode, size, rep, 1200000, 0])
    with (cl / 'series.tsv').open('w') as f:
        f.write('name\tmode\tframe_size\trepetition\toffered_pps\trc\n')
        for r in rows: f.write('\t'.join(map(str, r)) + '\n')
    out = m.common_load(cl); print('common_load: pass,', len(out), 'groups;', {(r['mode'], r['frame_size']): r['cycles_per_packet'] for r in out})
    (cl / 'zero-64-r2' / 'metadata.json').write_text(json.dumps(meta(False, gen='g9')))
    print('common_load: other generator ->', expect_fail(m.common_load, cl)[:70])
    (cl / 'zero-64-r2' / 'metadata.json').write_text(json.dumps(meta(True)))
    print('common_load: copy flag in zero run ->', expect_fail(m.common_load, cl)[:70])
    (cl / 'zero-64-r2' / 'metadata.json').write_text(json.dumps(meta(False)))
    series = cl / 'series.tsv'
    series.write_text(series.read_text().replace('zero-64-r2\tzero\t64\t2\t1200000',
                                                'zero-64-r2\tzero\t64\t2\t1200001'))
    print('common_load: unequal offered rate ->', expect_fail(m.common_load, cl))
print('all checks behave as intended')
