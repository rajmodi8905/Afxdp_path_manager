#!/usr/bin/env python3
"""Verify zero-copy reference socket setup without XPM-specific frame records."""
import argparse
import json
from pathlib import Path
import re


def verify(mode, text, interfaces):
    if mode == 'xdpsock':
        blocks = re.split(r'(?m)^UNCONN\s+', text)
        records = [{'interface': iface, 'queue': 0, 'zero_copy': True}
                   for iface in interfaces if any(f'{iface}:q0' in block and 'zc:1' in block for block in blocks)]
        passed = len(records) == len(interfaces)
    else:
        pattern = r'XPM_AF_XDP_SOCKET iface=(\S+) queue=(\d+) fd=(\d+) zc=(\d) shared=(\d) options_ok=(\d)'
        records = [{'interface': iface, 'queue': int(queue), 'fd': int(fd), 'zero_copy': zc == '1',
                    'shared_umem': shared == '1', 'options_ok': ok == '1'}
                   for iface, queue, fd, zc, shared, ok in re.findall(pattern, text) if iface in interfaces]
        passed = (set(row['interface'] for row in records) == set(interfaces)
                  and all(row['queue'] == 0 and row['zero_copy'] and row['options_ok'] for row in records)
                  and (len(interfaces) == 1 or any(row['shared_umem'] for row in records)))
    return {'passed': passed, 'mode': mode, 'expected_interfaces': interfaces, 'records': records}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('xdpsock', 'modern'))
    parser.add_argument('evidence', type=Path)
    parser.add_argument('interfaces', nargs='+')
    args = parser.parse_args()
    result = verify(args.mode, args.evidence.read_text(errors='replace'), args.interfaces)
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result['passed'] else 1)
