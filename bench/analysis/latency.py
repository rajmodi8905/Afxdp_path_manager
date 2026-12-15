#!/usr/bin/env python3
"""Summarize p50 and p99 latency samples for paper figures B, C, and E."""

from __future__ import annotations

import argparse
from pathlib import Path

try:
    from .summarize import run
except ImportError:
    from summarize import run

VARIANTS = {
    "combined_manager_native_only", "flash_vanilla",
    "combined_manager_onvm_only", "upstream_open_netvm",
    "direct_internal_handoff", "kni_physical_recirculation",
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--min-repetitions", type=int, default=5)
    args = parser.parse_args()
    run(args.input, args.output, args.min_repetitions,
        ("latency_p50_us", "latency_p99_us"), VARIANTS)
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
