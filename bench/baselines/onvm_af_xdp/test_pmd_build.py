#!/usr/bin/env python3
"""Experiment-E2 PMD build selection, refusal and recording.

Uses fake git checkouts; no DPDK build, root or NIC. Set DPDK_20_05_SOURCE to a
pristine DPDK v20.05 tree to also check that the patches apply to it.
"""

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
import pmd_build  # noqa: E402
sys.path.insert(0, str(ROOT / 'bench/review'))
from matched_plan import plan  # noqa: E402

STOCK_MANAGER = 'upstream/onvm/onvm_mgr/build/onvm_mgr'
REAL_RUN, REAL_POPEN = subprocess.run, subprocess.Popen


def git(directory, *arguments):
    environment = dict(os.environ, GIT_AUTHOR_NAME='t', GIT_AUTHOR_EMAIL='t@t', GIT_COMMITTER_NAME='t',
                       GIT_COMMITTER_EMAIL='t@t')
    return REAL_RUN(['git', '-C', str(directory), *arguments], check=True, text=True, capture_output=True,
                    env=environment).stdout.strip()


def repository(path, files):
    path.mkdir(parents=True, exist_ok=True)
    git(path, 'init', '-q')
    for name, text in files.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text(text)
    git(path, 'add', '-A')
    git(path, 'commit', '-qm', 'pinned')
    return git(path, 'rev-parse', 'HEAD')


class Fixture:
    """A fake stock build plus, optionally, a complete fake variant build."""

    def __init__(self, base):
        self.base = base
        self.build = base / 'build'
        self.here = base / 'here'
        self.here.mkdir()
        for name in (pmd_build.FIX, pmd_build.COUNTERS, 'initialization.c'):
            shutil.copy2(HERE / name, self.here / name)
        self.nf = base / 'nf'
        self.nf.write_bytes(b'stock nf')
        onvm_files = {'.gitignore': 'dpdk/\nbuild/\n', 'README': 'onvm\n'}
        dpdk_files = {'.gitignore': '*-gcc*\n', pmd_build.PATCHED_SOURCE: 'pristine pmd\n'}
        self.onvm_revision = repository(self.build / 'upstream', onvm_files)
        self.dpdk_revision = repository(self.build / 'upstream/dpdk', dpdk_files)
        self.config = self.build / 'upstream/dpdk' / pmd_build.TARGET / '.config'
        self.config.parent.mkdir(parents=True)
        self.config.write_text('CONFIG_RTE_LIBRTE_PMD_AF_XDP=y\n')
        (self.build / STOCK_MANAGER).parent.mkdir(parents=True)
        (self.build / STOCK_MANAGER).write_bytes(b'stock manager')
        (self.build / 'build-manifest.json').write_text(json.dumps({
            'nf_sha256': pmd_build.sha256(self.nf), 'sdk_config_sha256': pmd_build.sha256(self.config),
            'upstream_source_patches': []}))
        self.patches = [
            mock.patch.object(pmd_build, 'HERE', self.here), mock.patch.object(pmd_build, 'NF', self.nf),
            mock.patch.object(pmd_build, 'ONVM_REVISION', self.onvm_revision),
            mock.patch.object(pmd_build, 'DPDK_REVISION', self.dpdk_revision)]

    def __enter__(self):
        for item in self.patches:
            item.start()
        return self

    def __exit__(self, *exc):
        for item in reversed(self.patches):
            item.stop()

    def variant(self, variant='fixed'):
        base = pmd_build.root(self.build, variant)
        shutil.copytree(self.build / 'upstream', base / 'upstream', symlinks=True)
        (base / 'upstream/dpdk' / pmd_build.PATCHED_SOURCE).write_text('patched pmd ' + variant + '\n')
        manager = pmd_build.manager(self.build, variant)
        manager.write_bytes(b'patched manager ' + variant.encode())
        pmd_build.write_manifest(self.build, variant)
        return base


class SelectionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)

    def test_unset_selects_stock_with_the_unchanged_manager_path_and_no_checks(self):
        self.assertEqual('stock', pmd_build.selection({}))
        missing = self.base / 'no-build-here'
        for mode in ('af_xdp', 'mlx5'):
            variant, manager, evidence = pmd_build.select(missing, {}, mode)
            self.assertEqual(('stock', None), (variant, evidence))
            self.assertEqual(str(missing / 'upstream' / 'onvm/onvm_mgr/build/onvm_mgr'), str(manager))
        self.assertEqual('stock', pmd_build.select(missing, {pmd_build.ENV: 'stock'}, 'af_xdp')[0])

    def test_only_declared_variants_are_accepted(self):
        for value in ('fixed', 'fixed-counters'):
            self.assertEqual(value, pmd_build.selection({pmd_build.ENV: value}))
        for value in ('', 'Fixed', 'counters', 'fixed counters'):
            with self.assertRaisesRegex(pmd_build.BuildError, 'must be one of'):
                pmd_build.selection({pmd_build.ENV: value})

    def test_patch_and_flag_plan(self):
        self.assertEqual([], pmd_build.patches('stock'))
        self.assertEqual([pmd_build.FIX], [p.name for p in pmd_build.patches('fixed')])
        self.assertEqual([pmd_build.FIX, pmd_build.COUNTERS], [p.name for p in pmd_build.patches('fixed-counters')])
        self.assertEqual(('', '', '-DAF_XDP_TX_DIAG'), tuple(map(pmd_build.cflags, ('stock', 'fixed', 'fixed-counters'))))
        self.assertTrue(all(p.is_file() for p in pmd_build.patches('fixed-counters')))
        self.assertNotEqual(pmd_build.root(self.base, 'fixed'), pmd_build.root(self.base, 'stock'))

    def test_non_stock_is_refused_for_the_physical_mlx5_mode(self):
        with self.assertRaisesRegex(pmd_build.BuildError, 'net_af_xdp port mode'):
            pmd_build.select(self.base, {pmd_build.ENV: 'fixed'}, 'mlx5')

    def test_missing_selected_build_is_refused(self):
        with Fixture(self.base) as fixture:
            for variant in ('fixed', 'fixed-counters'):
                with self.assertRaisesRegex(pmd_build.BuildError, f'{variant} is missing; run setup_pmd.sh {variant}'):
                    pmd_build.select(fixture.build, {pmd_build.ENV: variant}, 'af_xdp')
            fixture.variant('fixed')
            with self.assertRaisesRegex(pmd_build.BuildError, 'fixed-counters is missing'):
                pmd_build.select(fixture.build, {pmd_build.ENV: 'fixed-counters'}, 'af_xdp')

    def test_complete_build_is_selected_with_provenance(self):
        with Fixture(self.base) as fixture:
            fixture.variant('fixed-counters')
            variant, manager, evidence = pmd_build.select(fixture.build, {pmd_build.ENV: 'fixed-counters'}, 'af_xdp')
            self.assertEqual('fixed-counters', variant)
            self.assertEqual(fixture.build / 'pmd/fixed-counters' / STOCK_MANAGER, manager)
            self.assertEqual('fixed-counters', evidence['pmd_variant'])
            self.assertEqual('-DAF_XDP_TX_DIAG', evidence['pmd_extra_cflags'])
            self.assertEqual([pmd_build.FIX, pmd_build.COUNTERS], [p['name'] for p in evidence['pmd_patches']])
            self.assertEqual(pmd_build.sha256(manager), evidence['manager_sha256'])
            built = json.loads((fixture.build / 'pmd/fixed-counters/build-manifest.json').read_text())
            self.assertEqual([pmd_build.FIX, pmd_build.COUNTERS], built['upstream_source_patches'])

    def test_stale_or_modified_builds_are_refused(self):
        def edit(path, text='changed\n'):
            Path(path).write_text(text)
        cases = {
            'patches': lambda f, b: edit(f.here / pmd_build.FIX, Path(f.here / pmd_build.FIX).read_text() + '\n'),
            'adapter': lambda f, b: edit(f.here / 'initialization.c'),
            'manager': lambda f, b: edit(pmd_build.manager(f.build, 'fixed')),
            'patched_source': lambda f, b: edit(b / 'upstream/dpdk' / pmd_build.PATCHED_SOURCE),
            'dpdk_only_pmd_modified': lambda f, b: edit(b / 'upstream/dpdk/untracked.c'),
            'onvm_checkout_clean': lambda f, b: edit(b / 'upstream/README'),
            'nf_same_as_stock': lambda f, b: edit(f.nf),
            'sdk_config_same_as_stock': lambda f, b: edit(b / 'upstream/dpdk' / pmd_build.TARGET / '.config'),
            'variant': lambda f, b: edit(b / 'build-manifest.json', json.dumps(dict(
                json.loads((b / 'build-manifest.json').read_text()), pmd_variant='fixed-counters'))),
            'cflags': lambda f, b: edit(b / 'build-manifest.json', json.dumps(dict(
                json.loads((b / 'build-manifest.json').read_text()), pmd_extra_cflags='-DAF_XDP_TX_DIAG'))),
        }
        for name, mutate in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as directory:
                with Fixture(Path(directory)) as fixture:
                    base = fixture.variant('fixed')
                    pmd_build.verify(fixture.build, 'fixed')
                    mutate(fixture, base)
                    with self.assertRaisesRegex(pmd_build.BuildError, rf'stale or modified \(.*{name}.*\)'):
                        pmd_build.select(fixture.build, {pmd_build.ENV: 'fixed'}, 'af_xdp')

    def test_pristine_variant_checkout_is_refused(self):
        with Fixture(self.base) as fixture:
            base = fixture.variant('fixed')
            git(base / 'upstream/dpdk', 'checkout', '--', pmd_build.PATCHED_SOURCE)
            with self.assertRaisesRegex(pmd_build.BuildError, 'dpdk_only_pmd_modified'):
                pmd_build.verify(fixture.build, 'fixed')

    def test_command_line(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(0, pmd_build.main(['patches', 'fixed-counters']))
            self.assertEqual(0, pmd_build.main(['cflags', 'fixed-counters']))
        self.assertEqual([str(HERE / pmd_build.FIX), str(HERE / pmd_build.COUNTERS), '-DAF_XDP_TX_DIAG'],
                         out.getvalue().splitlines())
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(64, pmd_build.main(['patches', 'bogus']))
            self.assertEqual(1, pmd_build.main(['verify', str(self.base), 'fixed']))


class RecordingTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.output = Path(directory.name)
        (self.output / 'raw').mkdir()
        self.evidence = {'pmd_variant': 'fixed-counters', 'manager': '/m', 'manager_sha256': 'abc'}

    def write(self, name, value):
        (self.output / name).write_text(value if isinstance(value, str) else json.dumps(value))

    def read(self, name):
        return json.loads((self.output / name).read_text())

    def test_summary_and_matched_audit_are_labelled_with_the_build_and_counters(self):
        diag = {'af_xdp_pmd_tx_diag': True, 'phase': 'process-exit', 'port_id': 0, 'queue': 0, 'bursts': 7}
        self.write('measurement-summary.json', {'variant': 'upstream_onvm_af_xdp', 'loss_pct': 0.5})
        self.write('raw/matched-baseline-audit.json', {'passed': True})
        self.write('raw/manager.log', 'text\n{"af_xdp_pmd_socket":true}\n' + json.dumps(diag) + '\n')
        pmd_build.record(self.output, self.evidence)
        self.assertEqual('before-launch', self.read(pmd_build.EVIDENCE)['phase'])
        pmd_build.annotate(self.output, self.evidence, require_diag=True)
        summary = self.read('measurement-summary.json')
        self.assertEqual(0.5, summary['loss_pct'])
        self.assertEqual('fixed-counters', summary[pmd_build.LABEL]['pmd_variant'])
        self.assertEqual([diag], summary[pmd_build.LABEL]['tx_diag'])
        self.assertEqual(summary[pmd_build.LABEL], self.read('raw/matched-baseline-audit.json')[pmd_build.LABEL])
        self.assertTrue(self.read('raw/matched-baseline-audit.json')['passed'])
        self.assertEqual('after-run', self.read(pmd_build.EVIDENCE)['phase'])

    def test_counters_run_without_counter_output_fails_only_after_a_completed_run(self):
        self.write('raw/manager.log', 'no records\n')
        with self.assertRaisesRegex(pmd_build.BuildError, 'no TX diagnostic record'):
            pmd_build.annotate(self.output, self.evidence, require_diag=True)
        pmd_build.annotate(self.output, self.evidence, require_diag=False)
        self.assertEqual([], self.read(pmd_build.EVIDENCE)['tx_diag'])

    def test_txpath_build_records_branch_counters(self):
        line = {'af_xdp_pmd_tx_path': True, 'port_id': 1, 'queue': 0, 'umem_pool': 'MProc_pktmbuf_pool',
                'direct': 9, 'copied': 0}
        evidence = dict(self.evidence, pmd_variant='fixed-txpath')
        self.write('raw/manager.log', json.dumps(line) + '\n')
        pmd_build.annotate(self.output, evidence, require_diag=True)
        self.assertEqual([line], self.read(pmd_build.EVIDENCE)['tx_path'])
        self.assertNotIn('tx_diag', self.read(pmd_build.EVIDENCE))
        self.write('raw/manager.log', 'none\n')
        with self.assertRaisesRegex(pmd_build.BuildError, 'no TX path record'):
            pmd_build.annotate(self.output, evidence, require_diag=True)

    def test_txpath_variant_is_patch_one_plus_three(self):
        self.assertEqual([pmd_build.FIX, pmd_build.PATH_COUNTERS], [p.name for p in pmd_build.patches('fixed-txpath')])
        self.assertEqual('-DAF_XDP_TX_PATH_DIAG', pmd_build.cflags('fixed-txpath'))
        self.assertTrue(all(p.is_file() for p in pmd_build.patches('fixed-txpath')))

    def test_fixed_build_has_no_counter_field_and_missing_outputs_are_skipped(self):
        pmd_build.annotate(self.output, dict(self.evidence, pmd_variant='fixed'), require_diag=True)
        self.assertNotIn('tx_diag', self.read(pmd_build.EVIDENCE))
        self.assertFalse((self.output / 'measurement-summary.json').exists())


class LauncherTests(unittest.TestCase):
    """launch.py refuses a bad selection before it touches host state."""

    class Stop(Exception):
        pass

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        spec = importlib.util.spec_from_file_location('onvm_af_xdp_launch_test', HERE / 'launch.py')
        self.launch = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.launch)
        self.root = self.base / 'repo'
        (self.root / 'bench/results').mkdir(parents=True)
        nf = self.root / 'bench/baselines/open_netvm/build/amma_onvm_l2fwd'
        nf.parent.mkdir(parents=True)
        p = plan('onvm-af-xdp', 1)
        self.config = self.base / 'matched.env'
        self.config.write_text(f"DUT_BENCH_CPUS={p['dut_cpus']}\nGEN_BENCH_CPUS={p['generator_cpus']}\n"
                               'BENCH_QUEUE_COUNT=1\nDUT_AF_XDP=a0\nDUT_DPDK=d0\nGEN_AF_XDP=ga0\nGEN_DPDK=gd0\n')
        self.output = self.root / 'bench/results/point'
        self.commands, self.spawned, self.affinity = [], [], []

    def run_launch(self, fixture, environment):
        nf = self.root / 'bench/baselines/open_netvm/build/amma_onvm_l2fwd'
        shutil.copy2(fixture.nf, nf)

        def run(arguments, *args, **kwargs):
            if arguments[0] == 'git':
                return REAL_RUN(arguments, *args, **kwargs)
            self.commands.append(list(map(str, arguments)))
            return subprocess.CompletedProcess(arguments, 0)

        def popen(arguments, *args, **kwargs):
            if arguments[0] == 'git':
                return REAL_POPEN(arguments, *args, **kwargs)
            self.spawned.append(list(map(str, arguments)))
            raise self.Stop()

        env = {'BENCH_POINT_MODE': '1', 'BENCH_CONFIG': str(self.config), 'BENCH_ONVM_NFS': '1',
               'ONVM_AFXDP_BUILD_ROOT': str(fixture.build), **environment}
        argv = ['launch.py', '--output', str(self.output), '--duration', '1', '--frame-size', '64',
                '--rate-pps', '1000', '--count', '1000']
        with mock.patch.object(self.launch, 'ROOT', self.root), mock.patch.object(pmd_build, 'NF', nf), \
                mock.patch.dict(os.environ, env), mock.patch.object(sys, 'argv', argv), \
                mock.patch.object(os, 'geteuid', return_value=0), \
                mock.patch.object(os, 'sched_setaffinity', create=True, side_effect=lambda *a: self.affinity.append(a)), \
                mock.patch.object(self.launch.resource, 'setrlimit'), \
                mock.patch.object(subprocess, 'run', side_effect=run), \
                mock.patch.object(subprocess, 'Popen', side_effect=popen), \
                contextlib.redirect_stderr(io.StringIO()):
            for name in ('BENCH_ONVM_PORT_MODE', pmd_build.ENV):
                if name not in environment:
                    os.environ.pop(name, None)
            self.launch.main()

    def assert_refused_before_host_changes(self, fixture, environment):
        with self.assertRaises(SystemExit) as raised:
            self.run_launch(fixture, environment)
        self.assertEqual(2, raised.exception.code)
        self.assertEqual(([], [], []), (self.commands, self.spawned, self.affinity))
        self.assertFalse(self.output.exists())

    def test_stock_default_launches_the_stock_manager_without_extra_evidence(self):
        with Fixture(self.base) as fixture:
            with self.assertRaises(self.Stop):
                self.run_launch(fixture, {})
            self.assertEqual(str(fixture.build / 'upstream' / 'onvm/onvm_mgr/build/onvm_mgr'), self.spawned[0][6])
            self.assertEqual(['default-route-before.txt', 'manager.log', 'nf', 'state'],
                             sorted(p.name for p in (self.output / 'raw').iterdir()))

    def test_selected_build_is_launched_and_recorded(self):
        with Fixture(self.base) as fixture:
            fixture.variant('fixed')
            with self.assertRaises(self.Stop):
                self.run_launch(fixture, {pmd_build.ENV: 'fixed'})
            self.assertEqual(str(pmd_build.manager(fixture.build, 'fixed')), self.spawned[0][6])
            evidence = json.loads((self.output / pmd_build.EVIDENCE).read_text())
            self.assertEqual(('fixed', 'after-run'), (evidence['pmd_variant'], evidence['phase']))
            self.assertIn('cleanup.sh', ' '.join(self.commands[-1]))

    def test_missing_or_invalid_selection_is_refused_before_host_changes(self):
        with Fixture(self.base) as fixture:
            self.assert_refused_before_host_changes(fixture, {pmd_build.ENV: 'fixed'})
            self.assert_refused_before_host_changes(fixture, {pmd_build.ENV: 'fixed-counters'})
            self.assert_refused_before_host_changes(fixture, {pmd_build.ENV: 'patched'})
            fixture.variant('fixed')
            self.assert_refused_before_host_changes(fixture, {pmd_build.ENV: 'fixed', 'BENCH_ONVM_PORT_MODE': 'mlx5'})
            (pmd_build.manager(fixture.build, 'fixed')).write_bytes(b'rebuilt outside setup_pmd.sh')
            self.assert_refused_before_host_changes(fixture, {pmd_build.ENV: 'fixed'})


def strip_diag(text):
    """Source with every `#ifdef AF_XDP_TX_DIAG` block removed, blank lines ignored."""
    kept, depth = [], 0
    for line in text.splitlines():
        directive = line.strip()
        if depth:
            depth += directive.startswith('#if') - (directive == '#endif' or directive.startswith('#endif '))
        elif directive == '#ifdef AF_XDP_TX_DIAG':
            depth = 1
        elif directive:
            kept.append(line)
    return kept


class PatchTests(unittest.TestCase):
    def test_patch_one_touches_only_the_tx_routines(self):
        text = (HERE / pmd_build.FIX).read_text()
        hunks = re.findall(r'^@@ [^@]+ @@ (\w+)\(', text, re.M)
        self.assertTrue(hunks)
        self.assertEqual({'af_xdp_tx_zc', 'af_xdp_tx_cp'}, set(hunks))
        self.assertEqual(['drivers/net/af_xdp/rte_eth_af_xdp.c'], re.findall(r'^\+\+\+ b/(\S+)', text, re.M))

    def test_patch_two_only_adds_lines(self):
        text = (HERE / pmd_build.COUNTERS).read_text()
        body = text[text.index('\ndiff --git'):]
        self.assertFalse([line for line in body.splitlines() if line.startswith('-') and not line.startswith('---')])

    def test_patches_apply_to_pristine_20_05_and_counters_compile_out(self):
        source = os.environ.get('DPDK_20_05_SOURCE') or str(ROOT / 'bench/.build/onvm_af_xdp/upstream/dpdk')
        pristine = Path(source) / pmd_build.PATCHED_SOURCE
        if not pristine.is_file():
            self.skipTest('set DPDK_20_05_SOURCE to a pristine DPDK v20.05 tree')
        with tempfile.TemporaryDirectory() as directory:
            tree = Path(directory)
            (tree / pmd_build.PATCHED_SOURCE).parent.mkdir(parents=True)
            shutil.copy2(pristine, tree / pmd_build.PATCHED_SOURCE)
            results = []
            for patch in (pmd_build.FIX, pmd_build.COUNTERS):
                for extra in (['--dry-run'], []):
                    with (HERE / patch).open() as stream:
                        REAL_RUN(['patch', '-p1', '--batch', '--forward', *extra], cwd=tree, stdin=stream,
                                 check=True, capture_output=True)
                results.append((tree / pmd_build.PATCHED_SOURCE).read_text())
        fixed, counters = results
        self.assertIn('xsk_ring_prod__submit(&txq->tx, count);\n\tkick_tx(txq);', fixed)
        self.assertEqual(2, fixed.count('pull_umem_cq(umem, umem->cq.size);'))
        self.assertEqual(strip_diag(fixed), strip_diag(counters))
        self.assertNotEqual(fixed, counters)


class ScriptTests(unittest.TestCase):
    def test_revisions_and_wraps_match_the_stock_build(self):
        setup = (HERE / 'setup.sh').read_text()
        setup_pmd = (HERE / 'setup_pmd.sh').read_text()
        matched = (ROOT / 'bench/review/matched_baselines.py').read_text()
        for value in (pmd_build.ONVM_REVISION, pmd_build.DPDK_REVISION, pmd_build.TARGET):
            for text in (setup, setup_pmd):
                self.assertIn(value, text)
        self.assertIn(pmd_build.ONVM_REVISION, matched)
        self.assertIn(pmd_build.DPDK_REVISION, matched)
        wraps = lambda text: re.findall(r'--wrap=\S+', text)
        self.assertTrue(wraps(setup))
        self.assertEqual(wraps(setup), wraps(setup_pmd))
        self.assertIn('-Wno-error${cflags:+ $cflags}', setup_pmd)
        self.assertIn('EXTRA_CFLAGS=-Wno-error HOST_EXTRA_CFLAGS=-Wno-error', setup)

    def test_setup_pmd_refuses_before_touching_anything(self):
        with tempfile.TemporaryDirectory() as directory:
            build = Path(directory) / 'build'
            build.mkdir()
            environment = dict(os.environ, ONVM_AFXDP_BUILD_ROOT=str(build))
            for arguments, code in (([], 64), (['stock'], 64), (['bogus'], 64), (['fixed'], 66),
                                    (['fixed-counters'], 66), (['fixed-txpath'], 66)):
                result = REAL_RUN(['bash', str(HERE / 'setup_pmd.sh'), *arguments], env=environment,
                                  capture_output=True, text=True)
                self.assertEqual(code, result.returncode, result.stderr)
            self.assertEqual([], list(build.iterdir()))


if __name__ == '__main__':
    unittest.main()
