#!/usr/bin/env python3
"""Hardware checks for the artifact revision, run before the multi-session campaign.

1. NEXT chain: a two-NF ONVM-only chain whose NFs return ONVM_NF_ACTION_NEXT
   (examples/next_forward), against the stock simple_forward chain as control.
   Each packet must reach the receiver with the expected hop count, and the
   manager's frame audit must be clean.
2. Regression: the same ONVM-only chain at fixed offered loads, alternating
   the earlier measured build (--old-harness) and this build, five runs each.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paths import HARNESS, hardware_lock  # noqa: E402

KEEP = ("rx_mpps", "offered_mpps", "loss_pct", "correctness_pass", "cleanup_verified",
        "generator_rate_pass", "latency_p50_us", "latency_p99_us", "classification")


def point(harness, out, rate, rep, label, extra=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("BENCH_", "AFXDP_ONVM_NF"))}
    env.update(extra or {})
    command = [sys.executable, "-B", str(harness / "bench/paper/run_point.py"),
               "--variant", "combined_manager_onvm_only", "--frame-size", "64",
               "--offered-pps", str(rate), "--duration", "30", "--repetition", str(rep),
               "--output", str(out), "--load-label", label]
    returncode = subprocess.run(command, env=env, cwd=harness).returncode
    summary = {}
    for name in ("point.json", "measurement-summary.json"):
        if (out / name).is_file():
            summary = json.loads((out / name).read_text())
            break
    git = subprocess.run(["git", "-C", str(harness), "rev-parse", "HEAD"], capture_output=True, text=True)
    return dict(label=label, harness_commit=git.stdout.strip(), rate_pps=rate, repetition=rep,
                returncode=returncode, output=str(out), **{k: summary.get(k) for k in KEEP})


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--old-harness", type=Path, required=True)
    parser.add_argument("--rates", default="3000000,3600000")
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("root is required")
    if args.output.exists():
        parser.error("use a fresh output directory")
    next_nf = HARNESS / "examples/next_forward/build/next_forward"
    if not os.access(next_nf, os.X_OK):
        parser.error(f"missing {next_nf}; build it as the repository user")
    old = args.old_harness.resolve()
    rows = []
    with hardware_lock():
        args.output.mkdir(parents=True)
        override = {"AFXDP_ONVM_NF_BINARIES": f"1={next_nf},2={next_nf}"}
        for rep in range(1, 4):
            for label, extra in (("next", override), ("control", None)):
                rows.append(point(HARNESS, args.output / f"{label}-r{rep}", 1_000_000, rep, label, extra))
        for rate in map(int, args.rates.split(",")):
            for rep in range(1, 6):
                builds = (("old", old), ("new", HARNESS))
                for label, harness in (builds if rep % 2 else builds[::-1]):
                    rows.append(point(harness, args.output / f"regression-{label}-{rate}-r{rep}",
                                      rate, rep, f"regression-{label}"))
    (args.output / "fix-checks.json").write_text(json.dumps(rows, indent=2) + "\n")


if __name__ == "__main__":
    main()
