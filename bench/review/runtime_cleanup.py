#!/usr/bin/env python3
"""Remove only inactive DPDK runtime directories proven to belong to our points.

Runtime state is distinct from results. Never remove the /run/dpdk parent,
generic rte prefixes, unproven prefixes, symlinks, or active/locked state.
"""

import argparse
import errno
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import stat

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = Path('/run/dpdk')
PREFIX = re.compile(r'(?:paper_gen_[0-9]+|b[1-4]_[A-Za-z0-9_]+|matched_onvm_[0-9]+|p4_adapter_[0-9]+|'
                    r'stage14_(?:native|kni)_[A-Za-z0-9_]+|'
                    r'(?:zc|afxdp|kni|onvm|flash|probe|bench)_[A-Za-z0-9_-]+)\Z')
SOCKET = re.compile(r'/(?:var/)?run/dpdk/([A-Za-z0-9_-]+)/mp_socket')


def point_prefixes(output, results):
    output, results = Path(output).resolve(), Path(results).resolve()
    if results not in output.parents:
        raise ValueError('Point must be strictly inside the benchmark results root')
    evidence = {}
    kni_prefixes = set()
    metadata = output / 'metadata.json'
    if not metadata.is_file():
        return evidence
    def add(prefix, source):
        if prefix.startswith('stage14_') and prefix not in kni_prefixes:
            return
        if PREFIX.fullmatch(prefix):
            evidence.setdefault(prefix, []).append(str(source))
    def arguments(value):
        if isinstance(value, dict):
            for item in value.values():
                arguments(item)
        elif isinstance(value, list):
            for i, item in enumerate(value):
                if item == '--file-prefix' and i + 1 < len(value) and isinstance(value[i + 1], str):
                    add(value[i + 1], metadata)
                elif isinstance(item, str) and item.startswith('--file-prefix='):
                    add(item.split('=', 1)[1], metadata)
                elif isinstance(item, (dict, list)):
                    arguments(item)
    data = json.loads(metadata.read_text())
    if (data.get('variant') == 'kni_physical_recirculation'
            and data.get('benchmark') == 'b4-kni-nic'):
        suffix = re.sub(r'[^A-Za-z0-9]', '_', output.name + '\n')
        kni_prefixes = {role + suffix for role in ('stage14_native_', 'stage14_kni_')}
        for prefix in kni_prefixes:
            add(prefix, str(metadata) + ':launcher-prefix-layout')
    arguments(data)
    # These launchers record metadata before EAL startup. A full tmpfs can
    # SIGBUS EAL before it prints the mp_socket path, so also recognize the
    # launcher's exact deterministic prefix for these named benchmark variants.
    layouts = {'dpdk_l2fwd': ('b1-dpdk', 'b1_dpdk_'),
               'combined_manager_native_only': ('b2-native', 'b2_native_'),
               'combined_manager_onvm_only': ('b3-onvm', 'b3_onvm_'),
               'zero_copy_ipc_o2a': ('b4-combined', 'b4_combined_')}
    layout = layouts.get(data.get('variant'))
    if layout and data.get('benchmark') == layout[0]:
        suffix = re.sub(r'[^A-Za-z0-9]', '_', output.name + '\n')
        add(layout[1] + suffix, str(metadata) + ':launcher-prefix-layout')
    raw = output / 'raw'
    if raw.exists():
        for path in raw.rglob('*.log'):
            if results not in path.resolve().parents or path.is_symlink():
                continue
            with path.open(errors='replace') as stream:
                start = stream.read(131072)
            for match in SOCKET.finditer(start):
                add(match.group(1), path)
    return evidence


def active_prefixes(runtime=RUNTIME):
    """Inspect explicit EAL prefixes and mapped runtime files in live processes."""
    active = set()
    for directory in Path('/proc').glob('[0-9]*'):
        try:
            args = [x.decode(errors='replace') for x in (directory / 'cmdline').read_bytes().split(b'\0') if x]
            for i, word in enumerate(args):
                if word == '--file-prefix' and i + 1 < len(args):
                    active.add(args[i + 1])
                elif word.startswith('--file-prefix='):
                    active.add(word.split('=', 1)[1])
            aliases = [str(runtime)] + (['/var/run/dpdk'] if Path(runtime) == RUNTIME else [])
            for line in (directory / 'maps').read_text(errors='replace').splitlines():
                for alias in aliases:
                    marker = alias + '/'
                    if marker in line:
                        active.add(line.split(marker, 1)[1].split('/', 1)[0])
        except (FileNotFoundError, ProcessLookupError):
            continue
        except PermissionError as exc:
            # A privileged cleanup must not infer inactivity from unreadable
            # live process mappings. Retry with sufficient permissions.
            raise RuntimeError('Cannot establish runtime inactivity: ' + str(directory)) from exc
    return active


def clean_prefix(prefix, evidence, runtime, active, apply):
    if not PREFIX.fullmatch(prefix) or not evidence:
        raise ValueError('Unproven or unsupported runtime prefix')
    runtime = Path(runtime)
    if runtime.is_symlink() or not runtime.is_dir():
        raise ValueError('Runtime root must be a real directory')
    path = runtime / prefix
    result = {'prefix': prefix, 'evidence': evidence, 'directory': str(path)}
    if prefix in active:
        return dict(result, status='skipped-active')
    try:
        info = path.lstat()
    except FileNotFoundError:
        return dict(result, status='absent')
    if not stat.S_ISDIR(info.st_mode):
        return dict(result, status='skipped-unsafe-directory')
    children = list(path.iterdir())
    handles = []
    allocated = 0
    try:
        for child in children:
            mode = child.lstat().st_mode
            if not (stat.S_ISREG(mode) or stat.S_ISSOCK(mode)):
                return dict(result, status='skipped-unsafe-entry', entry=child.name)
            allocated += child.lstat().st_blocks * 512
            if stat.S_ISREG(mode):
                fd = os.open(child, os.O_RDWR | os.O_NOFOLLOW)
                handles.append(fd)
                try:
                    # Cover both flock and POSIX byte-range locks used by EAL.
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as exc:
                    if exc.errno in (errno.EACCES, errno.EAGAIN):
                        return dict(result, status='skipped-locked', entry=child.name)
                    raise
        if not apply:
            return dict(result, status='eligible', allocated_bytes=allocated)
        # Every regular file is held exclusively before any entry is removed.
        # Child symlinks/directories were rejected, so deletion cannot escape.
        for child in children:
            child.unlink()
        path.rmdir()
        return dict(result, status='removed', allocated_bytes=allocated)
    finally:
        for fd in handles:
            os.close(fd)


def clean_points(outputs, results, runtime=RUNTIME, apply=True):
    proofs = {}
    for output in outputs:
        for prefix, evidence in point_prefixes(output, results).items():
            proofs.setdefault(prefix, set()).update(evidence)
    active = active_prefixes(runtime)
    return [clean_prefix(prefix, sorted(evidence), runtime, active, apply)
            for prefix, evidence in sorted(proofs.items())]


def clean_point(output, results):
    return clean_points([output], results)


def ensure_capacity(runtime=RUNTIME, minimum=512 * 1024 * 1024):
    available = shutil.disk_usage(runtime).free
    if available < minimum:
        raise RuntimeError(f'DPDK runtime filesystem has only {available} free bytes; need {minimum} before starting a point')
    return available


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--point', type=Path)
    parser.add_argument('--all-recorded-points', action='store_true')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('root required to verify all process mappings and EAL locks')
    if bool(args.point) == args.all_recorded_points:
        parser.error('choose one point or all recorded points')
    results = (ROOT / 'bench/results').resolve()
    outputs = [args.point] if args.point else sorted({p.parent for p in results.rglob('metadata.json')})
    with (results / '.paper-hardware.lock').open('rb') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        records = clean_points(outputs, results, apply=args.apply)
    report = {'applied': args.apply, 'runtime_root': str(RUNTIME), 'results_root': str(results),
              'removed_directories': sum(r['status'] == 'removed' for r in records),
              'freed_allocated_bytes': sum(r.get('allocated_bytes', 0) for r in records if r['status'] == 'removed'),
              'records': records}
    args.report.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({key: value for key, value in report.items() if key != 'records'}))


if __name__ == '__main__':
    main()
