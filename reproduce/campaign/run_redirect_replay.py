#!/usr/bin/env python3
"""Replay the archived redirect-only rates against the fused ONVM adapter."""
import argparse
import csv
import os
from pathlib import Path
import random
import signal

from run_e2 import Comparison, P4_INPUTS, REPO, XPM, hardware_lock, ndr

ARCHIVED_RATES = {64: 3_617_577, 128: 3_196_483, 1024: 3_579_296, 1518: 3_675_000}
SYSTEMS = ("xpm-redirect", "adapter-fused")


class Replay(Comparison):
    def environment(self, plan):
        env = super().environment(plan)
        env["BENCH_ISOLATE_IRQS"] = str(self.isolate_irqs)
        return env

    def replay(self):
        plans = {plan["kind"]: plan for plan in self.manifest["protocol"]["plans"]}
        self.isolate_irqs = 1
        for kind in SYSTEMS:
            self.active_plan = plans[kind]
            for size in (64, 1518):
                self.take_qual(self.active_plan, size)
        cases = [(kind, size, rate, 1, 5)
                 for kind in SYSTEMS for size, rate in ARCHIVED_RATES.items()]
        cases += [(kind, size, ARCHIVED_RATES[size], 0, 3)
                  for kind in SYSTEMS for size in (64, 128)]
        cases += [(kind, 128, 3_500_000, 1, 3) for kind in SYSTEMS]
        ndr.save(self.base / "replay-plan.json", {"cases": cases, "loss_limit_pct": .1,
                 "column_order": ["system", "bytes", "target_pps", "isolate_other_irqs", "repeats"],
                 "seed": 641285, "duration_seconds": 30})
        randomizer = random.Random(641285)
        for rep in range(1, 6):
            block = [case for case in cases if rep <= case[-1]]
            randomizer.shuffle(block)
            for kind, size, rate, self.isolate_irqs, _ in block:
                self.active_plan = plans[kind]
                self.point(self.active_plan["variant"], size, rate, 30,
                           f"irq-isolation-{self.isolate_irqs}", rep)
                self.write_summary()
        self.state.update(status="complete", current=None, completed_utc=ndr.now())
        self.flush()

    def write_summary(self):
        target = self.base / "replay-points.csv"
        temporary = target.with_suffix(".tmp")
        with temporary.open("w", newline="") as output:
            writer = csv.writer(output)
            writer.writerow(("system", "bytes", "target_pps", "isolate_other_irqs", "repeat", "validity",
                             "delivered_mpps", "loss_pct", "passes_0.1pct", "run"))
            for row in self.state["points"]:
                identity = row["identity"]
                if len(identity) != 8 or not identity[6].startswith("irq-isolation-"):
                    continue
                kind, _, _, size, rate, _, phase, rep = identity
                point = row.get("result", {})
                valid = row["classification"] == "valid"
                writer.writerow((kind, size, rate, phase[-1], rep, row["classification"],
                                 point.get("rx_mpps"), point.get("loss_pct"),
                                 ndr.loss_pass(point, .1) if valid else "", row["relative"]))
        temporary.replace(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("Root is required for test NIC setup")
    args.implementation_root = XPM
    args.baseline = REPO / "bench/.build/onvm_af_xdp"
    args.pmd = "fixed"
    args.paired_env = P4_INPUTS / "p4.env"
    args.generator = P4_INPUTS / "bench_capacitygen"
    args.systems = ("xpm-o2a", "adapter-fused")
    args.sizes = tuple(ARCHIVED_RATES)
    args.qualify_only = False
    checkouts = [REPO, XPM] + [args.baseline / root / repo for root in ("", "pmd/fixed")
                               for repo in ("upstream", "upstream/dpdk")]
    os.environ["GIT_CONFIG_COUNT"] = str(len(checkouts))
    for i, path in enumerate(checkouts):
        os.environ[f"GIT_CONFIG_KEY_{i}"] = "safe.directory"
        os.environ[f"GIT_CONFIG_VALUE_{i}"] = str(path)
    os.sched_setaffinity(0, {0})
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, ndr.stop)
    with hardware_lock():
        campaign = Replay(args)
        try:
            campaign.replay()
        except Exception as error:
            campaign.state.update(status="stopped", error=str(error))
            campaign.flush()
            raise


if __name__ == "__main__":
    main()
