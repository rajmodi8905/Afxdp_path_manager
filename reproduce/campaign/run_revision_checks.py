#!/usr/bin/env python3
"""Repeat the paired fixed-rate revision checks or the NEXT qualification."""
import argparse
import os
from pathlib import Path
import random

from run_followup import Series, ndr
from paths import hardware_lock, HARNESS, RESULTS, P4_INPUTS

STANDALONE = dict(BENCH_ONVM_NFS="1", BENCH_DUT_LCORES="24-31",
    BENCH_MANAGER_CORE="24", BENCH_EAL_MASTER_CORE="24",
    BENCH_DUT_IRQ_CPU="29", BENCH_ONVM_NF_CORES="26",
    BENCH_PORT1_RX_CORE="28", BENCH_PORT1_TX_CORE="25",
    BENCH_MATCHED_BASELINES="1")


def nf_paths(root):
    return [root / f"examples/{nf}/build/{nf}" for nf in ("bridge", "simple_forward")]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--old-onvm-inputs", type=Path, required=True)
    parser.add_argument("--old-onvm-root", type=Path, required=True)
    parser.add_argument("--old-onvm-source", type=Path,
                        help="Verified source checkout if the archived executable root lost Git metadata")
    parser.add_argument("--old-mixed-inputs", type=Path)
    parser.add_argument("--old-mixed-root", type=Path)
    parser.add_argument("--next-only", action="store_true")
    args = parser.parse_args()
    output = args.output.resolve()
    if (os.geteuid() != 0 or output.exists() or RESULTS.resolve() not in output.parents
            or (HARNESS / "bench/results").resolve() not in output.parents):
        parser.error("Root and a fresh path inside the harness's benchmark results root are required")
    paired = RESULTS / "p5-deployment/inputs/paired.env"
    matched = args.old_onvm_inputs / "matched.env"
    if args.next_only:
        with hardware_lock():
            output.mkdir()
            next_nf = HARNESS / "examples/next_forward/build/next_forward"
            run = Series(output / "next", P4_INPUTS, matched,
                         {"task": "two successive NEXT NFs and final OUT bridge", "queue_count": 1})
            run.freeze(next_nf, *nf_paths(HARNESS))
            opts = STANDALONE | {"BENCH_ONVM_NFS": "3", "BENCH_ONVM_NF_CORES": "26,27,30",
                                  "AFXDP_ONVM_NF_BINARIES": f"1={next_nf},2={next_nf}"}
            for rep in range(1, 6):
                point = run.point("combined_manager_onvm_only", 64, 100_000, 5, "next", rep, opts)
                if not ndr.loss_pass(point, 0):
                    raise RuntimeError("NEXT qualification failed")
        return
    if not args.old_mixed_inputs or not args.old_mixed_root:
        parser.error("The archived mixed-chain inputs and executable root are required")
    cases = [
        ("onvm-64", "combined_manager_onvm_only", 64, 4233905, matched,
         args.old_onvm_inputs, args.old_onvm_root, STANDALONE),
        ("redirect-64", "zero_copy_ipc_o2a", 64, 3617577, paired,
         args.old_mixed_inputs, args.old_mixed_root, {"BENCH_XDP_PROG": "xdp_redirect_prog"}),
        ("classifier-64", "zero_copy_ipc_o2a", 64, 2930486, paired,
         args.old_mixed_inputs, args.old_mixed_root, {"BENCH_XDP_PROG": "xdp_sock_prog"}),
        ("redirect-1518", "zero_copy_ipc_o2a", 1518, 3675000, paired,
         args.old_mixed_inputs, args.old_mixed_root, {"BENCH_XDP_PROG": "xdp_redirect_prog"}),
        ("classifier-1518", "zero_copy_ipc_o2a", 1518, 2867265, paired,
         args.old_mixed_inputs, args.old_mixed_root, {"BENCH_XDP_PROG": "xdp_sock_prog"}),
    ]
    with hardware_lock():
        output.mkdir()
        for label, variant, size, rate, config, old, old_root, opts in cases:
            series = Series(output / label, P4_INPUTS, config,
                            {"task": "fixed-rate old/new regression", "rate_pps": rate})
            series.freeze(old / "onvm_mgr_combined", old / "af_xdp_kern.o", old / "bench_capacitygen",
                          *nf_paths(HARNESS), *nf_paths(old_root))
            rng = random.Random(20261224 + size)
            for rep in range(1, 6):
                builds = [("old", old, old_root), ("new", P4_INPUTS, HARNESS)]
                rng.shuffle(builds)
                for name, artifacts, root in builds:
                    implementation = (args.old_onvm_source or root) if name == "old" and label == "onvm-64" else root
                    extra = opts | dict(BENCH_MANAGER_BINARY=str(artifacts / "onvm_mgr_combined"),
                        BENCH_BPF_OBJECT=str(artifacts / "af_xdp_kern.o"),
                        BENCH_CAPACITY_GENERATOR=str(old / "bench_capacitygen"),
                        BENCH_IMPLEMENTATION_ROOT=str(implementation))
                    try:
                        series.point(variant, size, rate, 30, name, rep, extra)
                    except ndr.SourceCensored:
                        # The audited source-censored trial remains in runs.json.
                        continue


if __name__ == "__main__":
    main()
