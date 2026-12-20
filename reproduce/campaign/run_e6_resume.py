"""Reacquire the matched scan, encrypt and monitor workload after audit repair."""
import argparse
import os
from pathlib import Path
import random
import signal

import run_followup as followup
from run_e1 import CAMPAIGN, HARNESS, RESULTS, write
from paths import hardware_lock


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if os.geteuid() != 0 or output.parent != CAMPAIGN / "e6":
        parser.error("the live runner requires root and a fresh E6 output directory")
    harness = HARNESS
    os.environ.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="safe.directory",
                      GIT_CONFIG_VALUE_0=str(harness))
    os.sched_setaffinity(0, {0})
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, followup.ndr.stop)

    with hardware_lock():
        output.parent.mkdir(parents=True, exist_ok=True)
        run_e6(output, harness)


def run_e6(output, harness):
    base = RESULTS / "p5-deployment"
    inputs = base / "inputs"
    managers = {64: base / "e5/inputs/onvm_mgr_combined",
                1518: base / "e5-1518/inputs/onvm_mgr_combined"}
    variant = "e5_throughput_o2a"
    common_loads = {64: 400_000, 1518: 10_000}
    seeds = {64: 805_819, 1518: 20_001}
    run = followup.Series(output, inputs, inputs / "paired.env", dict(
        task="E6", variant=variant, common_loads=common_loads, pdr_seeds=seeds,
        managers={size: str(path) for size, path in managers.items()},
        repetitions=5, policy="filter 25% of IPv4/UDP flows, verify forwarded ciphertext",
        audit_change="copy coverage uses total handoffs for IPv4/UDP frames",
        excluded_attempt="20261219T224237Z retained separately",
    ))
    run.environment["BENCH_IMPLEMENTATION_ROOT"] = str(harness)
    run.freeze(Path(__file__), Path(followup.__file__), *managers.values(),
               harness / "bench/zerocopy/audit.py", harness / "bench/p5/accounting.py",
               harness / "bench/p5/e5_traffic.py",
               harness / "examples/upstream/payload_scan/build/payload_scan",
               harness / "examples/upstream/aes_encrypt/build/aes_encrypt")
    rng = random.Random(612019)
    for size, rate in common_loads.items():
        modes = ["copy", "transfer"]
        selected = {"BENCH_MANAGER_BINARY": str(managers[size])}
        for mode in modes:
            result = run.point(variant, size, rate, 5, f"qualify-{mode}", 1,
                               followup.handoff(mode) | selected)
            if result["loss_pct"] > .1:
                raise RuntimeError(f"E6 qualification exceeded 0.1% unintended loss at {size} B in {mode}")
        for rep in range(1, 6):
            rng.shuffle(modes)
            for mode in modes:
                run.point(variant, size, rate, 30, f"real-nfs-{mode}", rep,
                          followup.handoff(mode) | selected)
        # Series.pdr and the paired controller use the same environment and
        # enforce the same five-confirmation loss threshold as forwarding.
        run.environment.update(selected)
        followup.paired_copy_pdr(run, variant, size, seeds[size], rng)
    write(output / "complete.json", dict(status="matched-real-workload-complete",
                                         points=len(run.rows)))


if __name__ == "__main__":
    main()
