#!/usr/bin/env python3
"""Apply the stock-ONVM-over-AF_XDP baseline SDK configuration.

Mirrors the .config edit in bench/baselines/onvm_af_xdp/setup.sh (repo
paper-final 6013cfa). buildcheck.sh --baseline-dpdk re-runs the worktree's own
setup.sh snippet against the cached .config and fails if it would change it,
so drift between this file and setup.sh is detected, not silently ignored.
"""
from pathlib import Path
import sys

VALUES = dict(CONFIG_RTE_LIBRTE_PMD_AF_XDP='y', CONFIG_RTE_LIBRTE_MLX5_PMD='y',
              CONFIG_RTE_LIBRTE_IFC_PMD='n', CONFIG_RTE_BUILD_SHARED_LIB='n',
              CONFIG_RTE_EAL_IGB_UIO='n', CONFIG_RTE_KNI_KMOD='n',
              CONFIG_RTE_LIBRTE_KNI='n')

path = Path(sys.argv[1])
lines = path.read_text().splitlines()
for key, value in VALUES.items():
    indexes = [i for i, line in enumerate(lines) if line.startswith(key + '=')]
    if len(indexes) > 1:
        raise SystemExit('Duplicate SDK configuration key: ' + key)
    if indexes:
        lines[indexes[0]] = key + '=' + value
    else:
        lines.append(key + '=' + value)
path.write_text('\n'.join(lines) + '\n')
