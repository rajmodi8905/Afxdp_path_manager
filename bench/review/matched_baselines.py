#!/usr/bin/env python3
"""Experiment 4 stock-kernel matched subset; real FLASH/AF_XDP-US excluded.

Run only after experiment 3 and its report pass. No complete review-item-4
claim is made by this subset. The controller never builds or installs kernels.
"""

import argparse
from collections import Counter
import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys

from chains import Chains
from matched_plan import all_plans
import ndrpdr as ndr

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'bench/common'))
from metadata import parse_env
sys.path.insert(0, str(ROOT / 'bench/baselines/onvm_af_xdp'))
import pmd_build
ONVM_REVISION = '61ce33a4ca6d3d7662bb091bdd8bcfc9a61c792d'
DPDK_REVISION = 'e2a234488854fdeee267a2aa582aa082fce01d6e'


def point_environment(plan, inputs, root, baseline):
    environment = {k: v for k, v in os.environ.items() if not k.startswith(('BENCH_', 'AFXDP_', 'ONVM_AFXDP_'))}
    environment.update({
        'BENCH_CAPACITY_MODE': '1', 'BENCH_MATCHED_BASELINES': '1',
        'BENCH_IMPLEMENTATION_ROOT': str(root),
        'BENCH_MANAGER_BINARY': str(inputs / 'onvm_mgr_combined'),
        'BENCH_BPF_OBJECT': str(inputs / 'af_xdp_kern.o'),
        'BENCH_CAPACITY_GENERATOR': str(inputs / 'bench_capacitygen'),
        'BENCH_CONFIG': str(inputs / 'matched.env'), 'ONVM_AFXDP_BUILD_ROOT': str(baseline),
        'BENCH_NATIVE_NFS': str(max(1, plan['native_nfs'])),
        'BENCH_ONVM_NFS': str(max(1, plan['onvm_nfs'])),
        'BENCH_DUT_LCORES': plan['dut_cpus'], 'BENCH_MANAGER_CORE': '24',
        'BENCH_EAL_MASTER_CORE': '24', 'BENCH_DUT_IRQ_CPU': '29',
        'BENCH_NATIVE_NF_CORES': ','.join(map(str, plan['nf_cores'])),
        'BENCH_ONVM_NF_CORES': ','.join(map(str, plan['nf_cores'])),
        'BENCH_PORT0_RX_CORE': '28', 'BENCH_PORT0_TX_CORE': '25',
        'BENCH_PORT1_RX_CORE': '28', 'BENCH_PORT1_TX_CORE': '25',
    })
    if plan['kind'] in ('native', 'onvm'):
        environment['BENCH_REQUIRE_ZERO_COPY_AUDIT'] = '1'
    if plan['kind'] == 'onvm-af-xdp' and pmd_build.ENV in os.environ:  # opt-in E2 PMD build
        environment[pmd_build.ENV] = os.environ[pmd_build.ENV]
    return environment


def expected_executables(plan, inputs, root, baseline):
    if plan['kind'] == 'native':
        return Counter({str(inputs / 'onvm_mgr_combined'): 1})
    if plan['kind'] == 'onvm':
        result = Counter({str(inputs / 'onvm_mgr_combined'): 1,
                          str(root / 'examples/bridge/build/bridge'): 1})
        if plan['length'] > 1:
            result[str(root / 'examples/simple_forward/build/simple_forward')] = plan['length'] - 1
        return result
    variant = pmd_build.selection(os.environ) if plan['kind'] == 'onvm-af-xdp' else 'stock'
    return Counter({str(pmd_build.manager(baseline, variant)): 1,
                    str(root / 'bench/baselines/open_netvm/build/amma_onvm_l2fwd'): plan['length']})


def validate_executables(metadata, expected, hashes, revision):
    actual = metadata.get('running_dut_executables', [])
    if Counter(item['path'] for item in actual) != expected:
        raise RuntimeError('Matched point ran the wrong binary or number of NF processes')
    if any(hashes.get(item['path']) != item['sha256'] for item in actual):
        raise RuntimeError('Matched running executable digest differs')
    if metadata.get('implementation_git_sha') != revision:
        raise RuntimeError('Matched implementation revision differs')


def related_files(output, plan):
    files = ['metadata.json', 'generator/result.json', 'raw/manager.log', 'raw/paper-thread-affinity.json',
             'raw/paper-efficiency.json', 'raw/state/capacity-steering.json']
    if plan['kind'] in ('stock-onvm', 'onvm-af-xdp'):
        files += ['raw/matched-baseline-audit.json']
        files += [f'raw/nf{number}.log' for number in range(1, plan['length'] + 1)]
    else:
        files += ['raw/zero-copy-audit.json']
        if plan['kind'] == 'native':
            files += ['raw/paper-native-stage-audit.json']
    return {name: ndr.digest(output / name) for name in files}


def verify_related(output, expected):
    if not expected:
        raise RuntimeError('Matched point has no related evidence digests')
    for name, digest in expected.items():
        if ndr.digest(output / name) != digest:
            raise RuntimeError('Matched raw/metadata evidence changed: ' + name)


def validate_resources(metadata, plan, affinity, efficiency, steering, config):
    for role, budget in (('dut', set(range(24, 32))), ('generator', set(range(1, 24)))):
        threads = affinity.get(role, [])
        if not threads or any(not thread['measured'] or not set(thread['measured']) <= budget for thread in threads):
            raise RuntimeError('Matched thread outside fixed CPU budget: ' + role)
    actual = metadata['running_dut_executables']
    mains = [t for t in affinity['dut'] if t['pid'] == t['tid']]
    if len(mains) != len(actual) or {t['pid'] for t in mains} != {item['pid'] for item in actual}:
        raise RuntimeError('Matched primary/NF main-thread affinity evidence incomplete')
    main_by_pid = {t['pid']: t['measured'] for t in mains}
    nf_cores = []
    for item in actual:
        cores = main_by_pid[item['pid']]
        primary = item['path'].endswith(('/onvm_mgr_combined', '/onvm_mgr'))
        if primary and cores != [24]:
            raise RuntimeError('Matched manager is not on CPU24')
        if not primary:
            if len(cores) != 1:
                raise RuntimeError('Matched NF main thread has no dedicated core')
            nf_cores.append(cores[0])
    if sorted(nf_cores) != ([] if plan['kind'] == 'native' else sorted(plan['nf_cores'])):
        raise RuntimeError('Matched NF workers differ from declared core prefix')
    command = metadata['generator_command']
    if (command.count('--queues') != 1 or command[command.index('--queues') + 1] != '11'
            or command.count('--flows') != 1 or command[command.index('--flows') + 1] != '56'):
        raise RuntimeError('Matched source queue/flow count differs')
    role = 'DUT_AF_XDP' if plan['kind'] == 'native' else 'DUT_DPDK'
    queue_plan = steering.get('queue_plan', {})
    if set(queue_plan) != {config[role]} or set(queue_plan[config[role]]) != {'0'} or steering.get('restored') is not True:
        raise RuntimeError('Matched DUT queue plan/restoration differs')
    active = queue_plan[config[role]]['0']
    if active['cpu'] != 29:
        raise RuntimeError('Matched active queue IRQ is not on CPU29')
    for phase in ('irqs_before', 'irqs_after'):
        entries = [entry for entry in efficiency[phase] if entry['irq'] == active['irq'] and entry['role'] == role]
        if len(entries) != 1 or entries[0]['cpus'] != '29':
            raise RuntimeError('Matched active IRQ placement differs during measurement')


def validate_point_resources(output, plan, config):
    read = lambda name: json.loads((output / name).read_text())
    validate_resources(read('metadata.json'), plan, read('raw/paper-thread-affinity.json'),
                       read('raw/paper-efficiency.json'), read('raw/state/capacity-steering.json'), config)


def requested_kinds(args):
    """The sorted --kinds subset, or None for the full matched set."""
    kinds = getattr(args, 'kinds', None)
    return sorted(kinds) if isinstance(kinds, (list, tuple)) and kinds else None


def selected_plans(kinds):
    """All 16 matched plans, or only those of the given kinds (order kept)."""
    plans = all_plans()
    return [plan for plan in plans if not kinds or plan['kind'] in kinds]


class Matched(Chains):
    def prepare(self):
        if subprocess.check_output(['git', '-C', str(ROOT), 'status', '--porcelain'], text=True).strip():
            raise RuntimeError('Matched source checkout must be committed and clean')
        baseline = self.args.baseline.resolve()
        upstream = baseline / 'upstream'
        for directory, expected in ((upstream, ONVM_REVISION), (upstream / 'dpdk', DPDK_REVISION)):
            revision = subprocess.check_output(['git', '-C', str(directory), 'rev-parse', 'HEAD'], text=True).strip()
            dirty = subprocess.check_output(['git', '-C', str(directory), 'status', '--porcelain'], text=True).strip()
            if revision != expected or dirty:
                raise RuntimeError('Matched upstream checkout differs: ' + str(directory))
        build_manifest = baseline / 'build-manifest.json'
        built = json.loads(build_manifest.read_text())
        manager = upstream / 'onvm/onvm_mgr/build/onvm_mgr'
        nf = ROOT / 'bench/baselines/open_netvm/build/amma_onvm_l2fwd'
        adapter = ROOT / 'bench/baselines/onvm_af_xdp/initialization.c'
        if (built['onvm_revision'] != ONVM_REVISION or built['dpdk_revision'] != DPDK_REVISION
                or built['upstream_source_patches'] or ndr.digest(manager) != built['manager_sha256']
                or ndr.digest(nf) != built['nf_sha256'] or ndr.digest(adapter) != built['initialization_adapter_sha256']):
            raise RuntimeError('Matched baseline build provenance differs')
        for name, source in {
            'onvm_mgr_combined': ROOT / 'onvm/onvm_mgr/build/onvm_mgr_combined',
            'af_xdp_kern.o': ROOT / 'onvm/onvm_mgr/afxdp/af_xdp_kern.o',
            'bench_capacitygen': self.args.generator.resolve(),
        }.items():
            shutil.copy2(source, self.inputs / name)
        overrides = {'DUT_BENCH_CPUS': '24-31', 'GEN_BENCH_CPUS': '1-23', 'BENCH_QUEUE_COUNT': '1',
                     'BENCH_REPETITIONS': '5', 'BENCH_FRAME_SIZES': '64,1024', 'BENCH_FIX_GOVERNOR': '1',
                     'BENCH_GEN_QUEUES': '11', 'BENCH_GEN_FLOWS': '56', 'BENCH_GEN_MASTER_CORE': '23'}
        lines = [line for line in (ROOT / 'bench/config/amma.env').read_text().splitlines()
                 if line.split('=', 1)[0] not in overrides]
        (self.inputs / 'matched.env').write_text('\n'.join(lines) + '\n' + ''.join(f'{k}={v}\n' for k, v in overrides.items()))
        # Pin every tracked input, plus actual ignored binaries and SDK config.
        tracked = subprocess.check_output(['git', '-C', str(ROOT), 'ls-files', '-z']).decode().split('\0')
        paths = {ROOT / name for name in tracked if name and (ROOT / name).is_file()}
        sdk_config = upstream / 'dpdk/x86_64-afxdp-onvm-linuxapp-gcc/.config'
        if ndr.digest(sdk_config) != built['sdk_config_sha256']:
            raise RuntimeError('Matched SDK configuration differs')
        paths.update({manager, nf, adapter, build_manifest, sdk_config,
                      ROOT / 'examples/bridge/build/bridge', ROOT / 'examples/simple_forward/build/simple_forward'})
        sdk = self.args.implementation_sdk.resolve()
        pinned = subprocess.check_output(['git', '-C', str(ROOT), 'ls-tree', 'HEAD', 'dpdk'], text=True).split()[2]
        if subprocess.check_output(['git', '-C', str(sdk), 'rev-parse', 'HEAD'], text=True).strip() != pinned:
            raise RuntimeError('Implementation SDK is not the pinned gitlink revision')
        paths.update({sdk / 'x86_64-native-linuxapp-gcc/.config',
                      sdk / 'x86_64-native-linuxapp-gcc/include/rte_config.h'})
        paths.update(p for p in self.inputs.iterdir() if p.is_file())
        variant = pmd_build.selection(os.environ)
        if variant != 'stock':  # opt-in E2 PMD build: verify and pin it
            pmd_build.verify(baseline, variant)
            paths.update({pmd_build.manager(baseline, variant), pmd_build.root(baseline, variant) / 'build-manifest.json',
                          *pmd_build.patches(variant)})
        plans = selected_plans(requested_kinds(self.args))
        protocol = {'experiment': '4-stock-kernel-subset', 'plans': plans,
                    'frame_sizes_including_fcs': [64, 1024], 'planned_cases': 2 * len(plans),
                    'qualifications': 'Zero loss at 100kpps for 5s: lengths1/4, both sizes, all four kinds (16 points)',
                    'search': '5s passing/failing survey,1% resolution; independent five-run 30s PDR confirmations',
                    'pdr_loss_pct': .1, 'latency': 'Five fresh 30s points at 50% of median confirmed actual PDR',
                    'dut_queues': 1, 'generator_queues': 11, 'flow_count': 56,
                    'cpu_budget': 'Eight NIC-local DUT CPUs24-31, generator1-23, orchestration0',
                    'baseline_root': str(baseline), 'implementation_root': str(ROOT),
                    'implementation_sdk': str(sdk), 'implementation_sdk_revision': pinned,
                    'excluded_components': {'real-FLASH': 'Requires the FLASH kernel routing API; no installation or reboot authorized by this controller',
                                            'AF_XDP-US': 'Separate upstream correctness investigation and qualification still required'},
                    'review_item_4_complete': False,
                    'claims': 'Finite observed PDR bounds and delivered-packet RTT; no RFC2544 certification. Native1 integrated fast path disclosed in plan.',
                    'git_sha': subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip()}
        if variant != 'stock':
            protocol['onvm_af_xdp_pmd'] = variant
        if requested_kinds(self.args):  # follow-up subset, e.g. E2 reruns only onvm-af-xdp
            protocol['kinds_subset'] = requested_kinds(self.args)
        manifest = {'created_utc': ndr.now(), 'protocol': protocol,
                    'sha256': {str(p.resolve()): ndr.digest(p) for p in sorted(paths)}}
        ndr.save(self.manifest_path, manifest)
        return manifest

    def verify(self):
        super().verify()
        if str(self.args.baseline.resolve()) != self.manifest['protocol']['baseline_root']:
            raise RuntimeError('Matched baseline root changed')
        if self.manifest['protocol'].get('onvm_af_xdp_pmd', 'stock') != pmd_build.selection(os.environ):
            raise RuntimeError('Matched AF_XDP PMD build selection changed')
        if self.manifest['protocol'].get('kinds_subset') != requested_kinds(self.args):
            raise RuntimeError('Matched kinds subset changed')

    def environment(self, plan):
        return point_environment(plan, self.inputs, ROOT, self.args.baseline.resolve())

    def validate_execution(self, output, plan):
        metadata = json.loads((output / 'metadata.json').read_text())
        expected = expected_executables(plan, self.inputs, ROOT, self.args.baseline.resolve())
        validate_executables(metadata, expected, self.manifest['sha256'], self.manifest['protocol']['git_sha'])
        validate_point_resources(output, plan, parse_env(self.inputs / 'matched.env'))
        return related_files(output, plan)

    def validate_cached(self, record):
        output = self.base / record['relative']
        verify_related(output, record.get('related_evidence_sha256'))
        if self.validate_execution(output, self.active_plan) != record['related_evidence_sha256']:
            raise RuntimeError('Matched related evidence set changed')

    def flush(self):
        self.state['updated_utc'] = ndr.now()
        ndr.save(self.state_path, self.state)
        lines = ['# Review experiment4: stock-kernel matched subset', '',
                 f"Status: {self.state['status']}; completed subset cases {len(self.state['cases'])}/"
                 f"{self.manifest['protocol'].get('planned_cases', 32) if getattr(self, 'manifest', None) else 32}.",
                 'Real FLASH and AF_XDP-US are excluded; this subset does not complete review item4.',
                 f"Current: {self.state['current']}", f"Error: {self.state['error']}", '',
                 '| Kind | Total NFs | Frame bytes | Confirmed PDR pps |', '|---|---:|---:|---:|']
        for case in self.state['cases'].values():
            p = case['plan']
            lines.append(f"| {p['kind']} | {p['length']} | {case['frame_size']} | {case['pdr']['rate_pps']} |")
        (self.base / 'progress.md').write_text('\n'.join(lines) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--generator', type=Path, required=True)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--implementation-sdk', type=Path, required=True)
    parser.add_argument('--qualify-only', action='store_true')
    parser.add_argument('--kinds', nargs='+', choices=sorted({p['kind'] for p in all_plans()}),
                        help='measure only these kinds (a follow-up subset; recorded in the protocol)')
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('root required')
    os.sched_setaffinity(0, {0})
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, ndr.stop)
    campaign = None
    with (ROOT / 'bench/results/.paper-hardware.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            campaign = Matched(args)
            campaign.run()
        except Exception as exc:
            if campaign is not None:
                campaign.state.update(status='stopped', error=str(exc))
                campaign.flush()
            raise


if __name__ == '__main__':
    main()
