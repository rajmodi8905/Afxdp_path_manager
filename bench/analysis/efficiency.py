#!/usr/bin/env python3
"""Summarize efficiency samples for paper figures C and F."""

from __future__ import annotations

import argparse
from pathlib import Path

try:
    from .summarize import run
except ImportError:
    from summarize import run

VARIANTS = {
    "combined_manager_onvm_only", "upstream_open_netvm",
    "direct_internal_handoff", "kni_physical_recirculation",
}
METRICS = (
    "cycles_per_packet", "cache_misses_per_packet",
    "context_switches_per_million_packets",
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--min-repetitions", type=int, default=5)
    args = parser.parse_args()
    run(args.input, args.output, args.min_repetitions, METRICS, VARIANTS)
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
