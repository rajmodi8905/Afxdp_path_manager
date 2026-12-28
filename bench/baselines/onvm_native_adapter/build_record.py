#!/usr/bin/env python3
"""Build record of the P4 adapter host: source commit, source digests, binary hashes.

write  -- called by build.sh after the NIC-free tests passed.
verify -- called by the launcher/campaign: the record must still describe the
          files on disk (sources unchanged since the build, same binaries).
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
RECORD = 'native-adapter-build-manifest.json'
NF = HERE / 'build/onvm_native_adapter_nf'
# Upstream NFs of the scan, encrypt and monitor workload, built from the stock tree.
UPSTREAM_NFS = {name: HERE / f'build/{name}-stock' for name in ('payload_scan', 'aes_encrypt', 'nf_router')}
# XPM sources compiled into the adapter unmodified, and the adapter's own.
XPM_SOURCES = ['onvm/onvm_mgr/afxdp/onvm_afxdp_nf_registry.c', 'onvm/onvm_mgr/afxdp/onvm_afxdp_nf_registry.h',
               'onvm/onvm_mgr/afxdp/nfs/afxdp_simple_forward.c', 'onvm/onvm_mgr/afxdp/nfs/afxdp_simple_forward.h',
               'onvm/onvm_mgr/afxdp/nfs/afxdp_flow_monitor.c', 'onvm/onvm_mgr/afxdp/nfs/afxdp_flow_monitor.h',
               'onvm/onvm_mgr/afxdp/nfs/afxdp_flow_monitor_table.h',
               'onvm/onvm_mgr/afxdp/onvm_afxdp_types.h', 'onvm/onvm_mgr/afxdp/onvm_afxdp_config.h',
               'onvm/onvm_mgr/afxdp/onvm_afxdp_pkt_helper.h', 'onvm/onvm_mgr/afxdp/onvm_afxdp_demand.h',
               'bench/common/bench_packet.h']
ADAPTER_SOURCES = ['bench/baselines/onvm_native_adapter/' + name for name in (
    'xpm_native_adapter.h', 'xpm_native_adapter.c', 'adapter_host.h', 'onvm_native_adapter_nf.c',
    'Makefile', 'build.sh', 'test_adapter.c', 'test_probe_nf.c')]


def sha256(path):
    path = Path(path)
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def git(*arguments):
    result = subprocess.run(['git', '-C', str(REPO), *arguments], text=True, capture_output=True)
    return result.stdout.strip() if result.returncode == 0 else None


def sources():
    return {name: {'sha256': sha256(REPO / name), 'git_blob_at_head': git('rev-parse', 'HEAD:' + name)}
            for name in XPM_SOURCES + ADAPTER_SOURCES}


def write(args):
    build_root = Path(args.build_root).resolve()
    status = git('status', '--porcelain', '--', *XPM_SOURCES, *ADAPTER_SOURCES)
    compiler = subprocess.run(['gcc', '--version'], text=True, capture_output=True).stdout.splitlines()[0]
    record = {
        'built_utc': datetime.now(timezone.utc).isoformat(), 'repository_head': git('rev-parse', 'HEAD'),
        'sources_clean_at_build': status == '', 'sources': sources(),
        'nf': str(Path(args.nf).resolve()), 'nf_sha256': sha256(args.nf),
        'upstream_nfs': {name: sha256(path) for name, path in (item.split('=', 1) for item in args.upstream_nf)},
        'xpm_adapter_library_sha256': sha256(args.library),
        'stock_onvm_build_root': str(build_root),
        'stock_build_manifest_sha256': sha256(build_root / 'build-manifest.json'),
        'stock_sdk_config_sha256': sha256(build_root / 'upstream/dpdk/x86_64-afxdp-onvm-linuxapp-gcc/.config'),
        'compiler': compiler,
        'xpm_side_flags': '-O3 -march=native -DUSE_COMBINED -DUSE_AFXDP -DALLOW_EXPERIMENTAL_API -fno-strict-aliasing',
        'nf_flags': 'DPDK legacy extapp (stock SDK) + -O3 -fcommon',
        'nic_free_tests': 'passed', 'test_log_sha256': sha256(args.test_log),
        'scope': 'ONVM NF host; XPM registry, simple_forward and flow_monitor compiled unmodified; the ONVM manager, '
                 'nflib, DPDK and PMD are the stock baseline builds (unchanged).',
        'qualification_status': 'not_run',
    }
    path = build_root / RECORD
    path.write_text(json.dumps(record, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'record': str(path), 'nf_sha256': record['nf_sha256'],
                      'sources_clean_at_build': record['sources_clean_at_build']}))
    return 0


def verify(build_root):
    """Evidence dict, or RuntimeError if the record no longer matches the files."""
    build_root = Path(build_root).resolve()
    path = build_root / RECORD
    if not path.is_file():
        raise RuntimeError('adapter build record missing; run onvm_native_adapter/build.sh')
    record = json.loads(path.read_text())
    failed = []
    if record.get('nf_sha256') != sha256(NF) or record.get('nf') != str(NF):
        failed.append('nf')
    for name, path in UPSTREAM_NFS.items():
        if not path.is_file() or record.get('upstream_nfs', {}).get(name) != sha256(path):
            failed.append(name)
    if record.get('stock_build_manifest_sha256') != sha256(build_root / 'build-manifest.json'):
        failed.append('stock_build')
    if not record.get('sources_clean_at_build'):
        failed.append('sources_dirty_at_build')
    for name, entry in record.get('sources', {}).items():
        if entry.get('sha256') != sha256(REPO / name):
            failed.append('source:' + name)
    if failed:
        raise RuntimeError('adapter build record is stale: ' + ', '.join(failed))
    return {'record': str(path), 'record_sha256': sha256(path), 'nf': str(NF), 'nf_sha256': record['nf_sha256'],
            'upstream_nfs': {name: {'path': str(path), 'sha256': sha256(path)} for name, path in UPSTREAM_NFS.items()},
            'repository_head_at_build': record['repository_head']}


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    w = sub.add_parser('write')
    for name in ('--repo', '--build-root', '--nf', '--library', '--test-log'):
        w.add_argument(name, required=True)
    w.add_argument('--upstream-nf', action='append', required=True, metavar='NAME=PATH')
    v = sub.add_parser('verify')
    v.add_argument('--build-root', required=True)
    args = parser.parse_args(argv)
    if args.command == 'write':
        return write(args)
    try:
        print(json.dumps(verify(args.build_root), indent=2))
    except RuntimeError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
