#!/usr/bin/env python3
"""Verify the released paper evidence, and optionally the runtime source snapshot."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]


def verify_hashes(files, root=ROOT):
    for name, expected in files.items():
        path = root / name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise SystemExit(f'Release checksum failed: {name}')


def verify_archive(root):
    with (ROOT / 'results/selected-runs.csv').open(newline='') as stream:
        files = {row['record']: row['sha256'] for row in csv.DictReader(stream)}
    generated = ROOT / 'paper/generated'
    failure = json.loads((generated / 'failure-provenance.json').read_text())
    files.update({f"{failure['series']}/{name}": digest
                  for name, digest in failure['files_sha256'].items()})
    verify_hashes(files, root)
    print(f"Verified {len(files)} archived measurement and trace files.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sources', action='store_true')
    parser.add_argument('--archive', type=Path, help='archived results-paper directory')
    args = parser.parse_args()
    manifest = json.loads((ROOT / 'results/release-manifest.json').read_text())
    verify_hashes(manifest['evidence_sha256'])
    print(f"Verified {len(manifest['evidence_sha256'])} release evidence files.")
    if args.archive:
        verify_archive(args.archive)
    if args.sources:
        verify_hashes(manifest['runtime_sha256'])
        indexed = subprocess.check_output(['git', 'ls-files', '--stage', 'dpdk'], cwd=ROOT, text=True)
        mode, commit, stage, path = indexed.split()
        if (mode, commit, stage, path) != ('160000', manifest['dpdk_gitlink'], '0', 'dpdk'):
            raise SystemExit('Release DPDK gitlink does not match the manifest')
        print(f"Verified {len(manifest['runtime_sha256'])} runtime inputs and the DPDK gitlink.")


if __name__ == '__main__':
    main()
