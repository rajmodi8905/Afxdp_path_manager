#!/usr/bin/env python3
"""Opt-in experiment-E2 selection of the baseline's DPDK 20.05 AF_XDP PMD build.

BENCH_ONVM_AFXDP_PMD=stock|fixed|fixed-counters|fixed-txpath|fixed-fastpoll selects the build; unset means
stock. stock is the pristine setup.sh build and is used exactly as before.
fixed and fixed-counters are separate builds that setup_pmd.sh makes under
<build root>/pmd/<variant>. They differ from stock only in the PMD's TX routine
(patch 1) and, for fixed-counters, compiled-in TX counters (patch 2) or, for
fixed-txpath (experiment P4), compiled-in TX branch counters (patch 3). A
selected build that is missing, stale or modified is refused.
fixed-fastpoll (setup_fastpoll.sh) is fixed with an OpenNetVM manager and forwarding NF that poll their
control messages as often as XPM. Its packet path is that of fixed.
"""

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ENV = 'BENCH_ONVM_AFXDP_PMD'
HERE = Path(__file__).resolve().parent
NF = HERE.parent / 'open_netvm/build/amma_onvm_l2fwd'
ONVM_REVISION = '61ce33a4ca6d3d7662bb091bdd8bcfc9a61c792d'
DPDK_REVISION = 'e2a234488854fdeee267a2aa582aa082fce01d6e'
TARGET = 'x86_64-afxdp-onvm-linuxapp-gcc'
MANAGER = 'upstream/onvm/onvm_mgr/build/onvm_mgr'
PATCHED_SOURCE = 'drivers/net/af_xdp/rte_eth_af_xdp.c'
FIX = 'dpdk-20.05-af_xdp-tx-1-submit-reap.patch'
COUNTERS = 'dpdk-20.05-af_xdp-tx-2-diag-counters.patch'
PATH_COUNTERS = 'dpdk-20.05-af_xdp-tx-3-path-counters.patch'
# variant: (patches applied in order, extra DPDK CFLAGS)
VARIANTS = {'stock': ((), ''), 'fixed': ((FIX,), ''),
            'fixed-counters': ((FIX, COUNTERS), '-DAF_XDP_TX_DIAG'),
            'fixed-txpath': ((FIX, PATH_COUNTERS), '-DAF_XDP_TX_PATH_DIAG'), 'fixed-fastpoll': ((FIX,), '')}
# The one variant that also changes OpenNetVM: patch, changed files, and its own forwarding NF.
POLLING = 'fixed-fastpoll'
POLLING_PATCH = 'onvm-control-polling.patch'
POLLING_SOURCES = ('onvm/onvm_mgr/main.c', 'onvm/onvm_nflib/onvm_nflib.c')
# Diagnostic variants: the JSON record their build prints (and must print).
DIAG_MARKERS = {'fixed-counters': 'af_xdp_pmd_tx_diag', 'fixed-txpath': 'af_xdp_pmd_tx_path'}
EVIDENCE = 'raw/af-xdp-pmd-build.json'
LABEL = 'af_xdp_pmd_build'


class BuildError(RuntimeError):
    pass


def sha256(path):
    path = Path(path)
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def same(*values):
    return values[0] is not None and all(value == values[0] for value in values)


def git(directory, *arguments):
    result = subprocess.run(['git', '-C', str(directory), *arguments], text=True, capture_output=True)
    return result.stdout if result.returncode == 0 else None


def selection(environ):
    variant = environ.get(ENV, 'stock')
    if variant not in VARIANTS:
        raise BuildError(f'{ENV} must be one of: ' + ', '.join(VARIANTS))
    return variant


def root(build_root, variant):
    return Path(build_root) if variant == 'stock' else Path(build_root) / 'pmd' / variant


def manager(build_root, variant):
    return root(build_root, variant) / MANAGER


def forwarding_nf(build_root, variant):
    return root(build_root, variant) / 'nf/amma_onvm_l2fwd' if variant == POLLING else NF


def patches(variant):
    return [HERE / name for name in VARIANTS[variant][0]]


def cflags(variant):
    return VARIANTS[variant][1]


def patch_digests(variant):
    return [{'name': path.name, 'sha256': sha256(path)} for path in patches(variant)]


def describe(build_root, variant):
    """What the build at root(build_root, variant) is, from its files."""
    base = root(build_root, variant)
    dpdk = base / 'upstream/dpdk'
    extra = {}
    if variant == POLLING:
        extra = {'onvm_patch_sha256': sha256(HERE / POLLING_PATCH), 'forwarding_nf': str(forwarding_nf(build_root, variant)),
                 'onvm_sources': {name: sha256(base / 'upstream' / name) for name in POLLING_SOURCES}}
    return {**extra, 'pmd_variant': variant, 'onvm_revision': (git(base / 'upstream', 'rev-parse', 'HEAD') or '').strip(),
            'dpdk_revision': (git(dpdk, 'rev-parse', 'HEAD') or '').strip(), 'target': TARGET,
            'sdk_config_sha256': sha256(dpdk / TARGET / '.config'), 'manager_sha256': sha256(manager(build_root, variant)),
            'nf_sha256': sha256(forwarding_nf(build_root, variant)), 'initialization_adapter_sha256': sha256(HERE / 'initialization.c'),
            'pmd_patches': patch_digests(variant), 'pmd_extra_cflags': cflags(variant),
            'patched_source': PATCHED_SOURCE, 'patched_source_sha256': sha256(dpdk / PATCHED_SOURCE),
            'stock_build_manifest_sha256': sha256(Path(build_root) / 'build-manifest.json')}


def write_manifest(build_root, variant):
    """Called by setup_pmd.sh after a successful build."""
    result = describe(build_root, variant)
    result.update(built_utc=datetime.now(timezone.utc).isoformat(),
                  upstream_source_patches=[item['name'] for item in result['pmd_patches']],
                  nf_reused_from_stock_build=variant != POLLING, installed_system_packages=False,
                  scope='DPDK 20.05 net_af_xdp TX routine only; manager rebuilt against it with the stock '
                        'SDK configuration and adapter. The stock NF is reused: ONVM NFs never call the PMD TX routine.',
                  qualification_status='not_run')
    path = root(build_root, variant) / 'build-manifest.json'
    path.write_text(json.dumps(result, indent=2) + '\n')
    return result


def verify(build_root, variant):
    """Provenance evidence for a non-stock build, or BuildError."""
    if variant == 'stock' or variant not in VARIANTS:
        raise BuildError('verify() checks the opt-in E2 builds only')
    base, binary = root(build_root, variant), manager(build_root, variant)
    manifest_path = base / 'build-manifest.json'
    if not binary.is_file() or not manifest_path.is_file():
        raise BuildError(f'selected PMD build {variant} is missing; run setup_pmd.sh {variant}')
    built = json.loads(manifest_path.read_text())
    stock_path = Path(build_root) / 'build-manifest.json'
    stock = json.loads(stock_path.read_text()) if stock_path.is_file() else {}
    actual = describe(build_root, variant)
    upstream, dpdk = base / 'upstream', base / 'upstream/dpdk'
    # The DPDK checkout's own changes are checked below; ignore them here.
    onvm_status = git(upstream, 'status', '--porcelain', '--ignore-submodules=dirty')
    dpdk_status = git(dpdk, 'status', '--porcelain')
    checks = {
        'variant': built.get('pmd_variant') == variant,
        'onvm_revision': same(ONVM_REVISION, built.get('onvm_revision'), actual['onvm_revision']),
        'dpdk_revision': same(DPDK_REVISION, built.get('dpdk_revision'), actual['dpdk_revision']),
        'patches': all(item['sha256'] for item in actual['pmd_patches']) and built.get('pmd_patches') == actual['pmd_patches'],
        'cflags': built.get('pmd_extra_cflags') == actual['pmd_extra_cflags'],
        'manager': same(actual['manager_sha256'], built.get('manager_sha256')),
        'adapter': same(actual['initialization_adapter_sha256'], built.get('initialization_adapter_sha256')),
        'nf_same_as_stock': same(actual['nf_sha256'], built.get('nf_sha256'), stock.get('nf_sha256')),
        'sdk_config_same_as_stock': same(actual['sdk_config_sha256'], built.get('sdk_config_sha256'),
                                         stock.get('sdk_config_sha256')),
        'onvm_checkout_clean': onvm_status is not None and not onvm_status.strip(),
        'dpdk_only_pmd_modified': dpdk_status is not None and dpdk_status.splitlines() == [' M ' + PATCHED_SOURCE],
        'patched_source': same(actual['patched_source_sha256'], built.get('patched_source_sha256')),
    }
    if variant == POLLING:
        checks['nf_same_as_stock'] = same(actual['nf_sha256'], built.get('nf_sha256'))
        checks['onvm_checkout_clean'] = onvm_status is not None and sorted(onvm_status.splitlines()) == [' M ' + name for name in POLLING_SOURCES]
        checks['onvm_patch'] = same(actual['onvm_patch_sha256'], built.get('onvm_patch_sha256')) and built.get('onvm_sources') == actual['onvm_sources']
    failed = sorted(name for name, passed in checks.items() if not passed)
    if failed:
        raise BuildError(f'selected PMD build {variant} is stale or modified ({", ".join(failed)}); '
                         f'rerun setup_pmd.sh {variant}')
    return {'pmd_variant': variant, 'build_root': str(base), 'manager': str(binary),
            'build_manifest_sha256': sha256(manifest_path), **{key: actual[key] for key in (
                'manager_sha256', 'pmd_patches', 'pmd_extra_cflags', 'patched_source', 'patched_source_sha256',
                'dpdk_revision', 'onvm_revision', 'stock_build_manifest_sha256')},
            'verified': sorted(checks), **{key: actual[key] for key in ('onvm_patch_sha256', 'onvm_sources', 'forwarding_nf', 'nf_sha256') if variant == POLLING}}


def select(build_root, environ, mode):
    """(variant, manager path, evidence); evidence is None for stock."""
    variant = selection(environ)
    if variant == 'stock':
        return variant, manager(build_root, variant), None
    if mode != 'af_xdp':
        raise BuildError(f'{ENV}={variant} applies only to the net_af_xdp port mode')
    return variant, manager(build_root, variant), verify(build_root, variant)


def save(path, data):
    temporary = Path(str(path) + '.pending')
    temporary.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')
    temporary.replace(path)


def tx_diag_records(log, marker='af_xdp_pmd_tx_diag'):
    records = []
    if Path(log).is_file():
        for line in Path(log).read_text(errors='replace').splitlines():
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict) and entry.get(marker) is True:
                records.append(entry)
    return records


def record(output, evidence):
    """Before launch: the selection and build provenance, in the run's raw evidence."""
    save(Path(output) / EVIDENCE, dict(evidence, phase='before-launch'))


def annotate(output, evidence, require_diag):
    """After the run: label the summary and the matched audit so a result from a
    non-stock build cannot be read as stock, and keep the TX counters."""
    output = Path(output)
    label = dict(evidence)
    if evidence['pmd_variant'] == 'fixed-counters':
        label['tx_diag'] = tx_diag_records(output / 'raw/manager.log')
        if require_diag and not label['tx_diag']:
            raise BuildError('fixed-counters run printed no TX diagnostic record')
    if evidence['pmd_variant'] == 'fixed-txpath':
        label['tx_path'] = tx_diag_records(output / 'raw/manager.log', DIAG_MARKERS['fixed-txpath'])
        if require_diag and not label['tx_path']:
            raise BuildError('fixed-txpath run printed no TX path record')
    save(output / EVIDENCE, dict(label, phase='after-run'))
    for path in (output / 'measurement-summary.json', output / 'raw/matched-baseline-audit.json'):
        if path.is_file():
            data = json.loads(path.read_text())
            data[LABEL] = label
            save(path, data)


def main(arguments):
    usage = 'usage: pmd_build.py patches|cflags VARIANT | manifest|verify BUILD_ROOT VARIANT'
    if len(arguments) == 2 and arguments[0] in ('patches', 'cflags') and arguments[1] in VARIANTS:
        print('\n'.join(map(str, patches(arguments[1]))) if arguments[0] == 'patches' else cflags(arguments[1]))
        return 0
    if len(arguments) == 3 and arguments[0] in ('manifest', 'verify') and arguments[2] in VARIANTS:
        try:
            result = (write_manifest if arguments[0] == 'manifest' else verify)(arguments[1], arguments[2])
        except BuildError as error:
            print(error, file=sys.stderr)
            return 1
        print(json.dumps(result, indent=2))
        return 0
    print(usage, file=sys.stderr)
    return 64


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
