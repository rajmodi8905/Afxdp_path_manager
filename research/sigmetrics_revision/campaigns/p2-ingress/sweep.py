#!/usr/bin/env python3
"""P2 ingress campaign: generate the point list and run it point by point.

  sweep.py plan --phase pilot|A|B|C [--knees knees.json] > points.json   (no root)
  sweep.py run  --points points.json --inputs DIR --binaries DIR \
                --output bench/results/p2-ingress-<date> \
                [--hardware-lock FILE | --dry-run]  (root for live runs)

`plan` writes the pre-registered points of plan.md as JSON. Each point names
its block, variant, frame size, offered rate, repetition, manager binary
(by build label) and the extra launcher environment of its intervention.
Points whose intervention needs a manual root step (NIC ring size) or a
different generator build carry a `manual` note; `run` refuses them unless
--accept-manual LABEL confirms that step was done for that block.

`run` calls bench/paper/run_point.py once per point with the environment the
NDR/PDR campaign uses (capacity mode, two native NFs, frozen inputs) plus
BENCH_NIC_SERIES=1, records raw/p2-point.json, cleans the point's DPDK
runtime state like ndrpdr.py, and appends to <output>/progress.jsonl so an
interrupted campaign resumes at the first point not yet recorded.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
INGRESS = {"zero_copy_ipc_o2a": ("DUT_DPDK", "port1"),
           "combined_manager_onvm_only": ("DUT_DPDK", "port1"),
           "combined_manager_native_only": ("DUT_AF_XDP", "port0")}

# Offered rates (Mpps) bracketing the archived O2A threshold failures of E1
# (research/sigmetrics_revision/campaigns/e1-historical/stage-accounting.csv).
O2A_GRID = {
    64: [3.00, 3.15, 3.25, 3.35, 3.45, 3.55, 3.65, 3.75, 3.85],
    128: [2.95, 3.05, 3.15, 3.20, 3.25, 3.30, 3.40, 3.50],
    1024: [2.60, 2.75, 2.85, 2.95, 3.25, 3.55, 3.65, 3.80],
}
# Overhead check: a rate every archived O2A run passed, and one near the knee.
OVERHEAD_RATES = {64: [2.95, 3.65], 128: [2.93, 3.19], 1024: [2.60, 3.59]}
OVERHEAD_BUILDS = [("default", {}), ("ingress", {}),
                   ("ingress", {"AFXDP_PROFILE_INGRESS_PERIOD_US": "0"}),
                   ("ingress", {"AFXDP_PROFILE_INGRESS_PERIOD_US": "10000"})]
# Phase C: one variable at a time; build label -> manager binary file name.
INTERVENTIONS = [
    # (block, build label, extra environment, manual step)
    ("I0-baseline", "ingress", {}, None),
    ("I1-umem-half", "ingress-frames32768", {}, None),
    ("I1-umem-double", "ingress-frames131072", {}, None),
    ("I2-fill4096", "ingress-fill4096", {}, None),
    ("I2-fill16384", "ingress-fill16384", {}, None),
    ("I3-refill-batch32", "ingress-refillbatch32", {}, None),
    ("I3-refill-min128", "ingress-refillmin128", {}, None),
    ("I4-rq-half", "ingress", {}, "ethtool -G $DUT_DPDK rx <half of recorded default>"),
    ("I4-rq-double", "ingress", {}, "ethtool -G $DUT_DPDK rx <double of recorded default>"),
    ("I5-irq-on-rx-poller", "ingress", {"BENCH_DUT_DPDK_IRQ_CPU": "PORT1_RX_CORE"}, None),
    ("I6-burst16", "ingress", {}, "generator built with -DBENCH_GEN_MIN_BURST=16"),
    ("I6-burst64", "ingress", {}, "generator built with -DBENCH_GEN_MIN_BURST=64"),
]
BUILD_FLAGS = {
    "default": "",
    "ingress": "-DAFXDP_PROFILE_INGRESS",
    "ingress-frames32768": "-DAFXDP_PROFILE_INGRESS -DAFXDP_NUM_FRAMES=32768",
    "ingress-frames131072": "-DAFXDP_PROFILE_INGRESS -DAFXDP_NUM_FRAMES=131072",
    "ingress-fill4096": "-DAFXDP_PROFILE_INGRESS -DAFXDP_FILL_RING_SIZE=4096",
    "ingress-fill16384": ("-DAFXDP_PROFILE_INGRESS -DAFXDP_FILL_RING_SIZE=16384 "
                          "-DAFXDP_RX_RING_SIZE=16384"),
    "ingress-refillbatch32": "-DAFXDP_PROFILE_INGRESS -DAFXDP_FILL_REFILL_BATCH=32",
    "ingress-refillmin128": "-DAFXDP_PROFILE_INGRESS -DAFXDP_FILL_REFILL_MIN=128",
}


def point(block, variant, size, mpps, rep, build, env=None, manual=None):
    return {"block": block, "variant": variant, "frame_size": size,
            "offered_pps": int(round(mpps * 1e6)), "repetition": rep, "build": build,
            "environment": dict(env or {}), "manual": manual}


def plan_phase(phase: str, knees: dict | None = None) -> list[dict]:
    points = []
    if phase == "pilot":
        controls = (
            ("release", "default", {"BENCH_NIC_SERIES": "0"}),
            ("inline", "ingress", {"BENCH_NIC_SERIES": "0", "AFXDP_PROFILE_INGRESS_PERIOD_US": "0"}),
            ("sampler", "ingress", {"BENCH_NIC_SERIES": "0"}),
            ("sampler-nic", "ingress", {}),
        )
        for rep in (1, 2):
            ordered = controls if rep == 1 else reversed(controls)
            for label, build, env in ordered:
                points.append(point("pilot-" + label, "zero_copy_ipc_o2a", 64, 2.95, rep, build, env))
    elif phase == "A":
        for size, rates in O2A_GRID.items():
            for rep in (1, 2, 3):
                for mpps in rates:
                    points.append(point("A-o2a", "zero_copy_ipc_o2a", size, mpps, rep, "ingress"))
        for variant in ("combined_manager_native_only", "combined_manager_onvm_only"):
            for size, rates in O2A_GRID.items():
                own = (knees or {}).get(variant, {}).get(str(size), [])
                for rep in (1, 2):
                    for mpps in sorted(set(rates) | set(own)):
                        points.append(point("A-control", variant, size, mpps, rep, "ingress"))
    elif phase == "B":
        for size, rates in OVERHEAD_RATES.items():
            for rep in range(1, 6):
                for mpps in rates:
                    # interleaved: every build at a rate before the next rate
                    for build, env in OVERHEAD_BUILDS:
                        label = build + ("-period" + env["AFXDP_PROFILE_INGRESS_PERIOD_US"]
                                         if env else "")
                        points.append(point("B-" + label, "zero_copy_ipc_o2a", size, mpps,
                                            rep, build, env))
    elif phase == "C":
        if not knees or "zero_copy_ipc_o2a" not in knees:
            raise ValueError("phase C needs --knees with the phase A O2A knee per size")
        for block, build, env, manual in INTERVENTIONS:
            for size in (64, 1024):
                knee = knees["zero_copy_ipc_o2a"][str(size)]
                for rep in (1, 2, 3):
                    for mpps in (knee - 0.1, knee, knee + 0.1):
                        points.append(point("C-" + block, "zero_copy_ipc_o2a", size,
                                            round(mpps, 3), rep, build, env, manual))
    else:
        raise ValueError("phase must be pilot, A, B or C")
    return points


def point_dir(base: Path, p: dict) -> Path:
    return (base / "points" / p["block"] / p["variant"] / str(p["frame_size"])
            / f"{p['offered_pps']}-r{p['repetition']}")


def point_environment(p: dict, inputs: Path, binaries: Path, config: dict) -> dict:
    """The environment ndrpdr.py gives run_point.py, plus the P2 switches."""
    paired = p["variant"] == "zero_copy_ipc_o2a"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("BENCH_", "AFXDP_PROFILE_INGRESS_"))}
    env.update({
        "BENCH_CAPACITY_MODE": "1", "BENCH_NATIVE_NFS": "2",
        "BENCH_IMPLEMENTATION_ROOT": str(ROOT),
        "BENCH_MANAGER_BINARY": str(binaries / f"onvm_mgr_combined.{p['build']}"),
        "BENCH_BPF_OBJECT": str(inputs / "af_xdp_kern.o"),
        "BENCH_CAPACITY_GENERATOR": str(inputs / "bench_capacitygen"),
        "BENCH_CONFIG": str(inputs / ("paired.env" if paired else "standalone.env")),
        "BENCH_FLASH_SINGLE_QUEUE_IRQ_CPU": "31",
        "BENCH_REQUIRE_ZERO_COPY_AUDIT": "1",
        "BENCH_NIC_SERIES": "1",
    })
    if paired:
        env["BENCH_PAIRED_IRQ_CPU"] = "23"
    for key, value in p["environment"].items():
        env[key] = config.get(value, value) if value == "PORT1_RX_CORE" else value
    return env


def recorded(output: Path) -> dict[str, int]:
    progress = output / "progress.jsonl"
    if not progress.exists():
        return {}
    records = (json.loads(line) for line in progress.read_text().splitlines() if line)
    return {record["directory"]: record["status"] for record in records}


def pilot_errors(directory: Path, p: dict, env: dict) -> list[str]:
    result = json.loads((directory / "point.json").read_text())
    errors = []
    if result.get("generator_rate_pass") is not True or result["loss_pct"] > 0.1:
        errors.append("pilot exceeds the generator rate tolerance or the 0.1% loss limit")
    raw = directory / "raw"
    instrumented = p["build"] == "ingress"
    sampled = instrumented and env.get("AFXDP_PROFILE_INGRESS_PERIOD_US") != "0"
    for filename, expected in (
        ("ingress-profile.json", instrumented),
        ("ingress-series.csv.gz", instrumented),
        ("ingress-threads.csv.gz", instrumented),
        ("nic-series.jsonl", env["BENCH_NIC_SERIES"] == "1"),
    ):
        if (raw / filename).is_file() != expected:
            errors.append(f"pilot {'missing' if expected else 'unexpected'} {filename}")
    if instrumented and (raw / "ingress-profile.json").is_file():
        try:
            ticks = json.loads((raw / "ingress-profile.json").read_text())["sampler"]["ticks"]
            if sampled != (ticks > 0):
                errors.append("pilot ingress sampler ticks disagree with its configured state")
        except (ValueError, TypeError, KeyError):
            errors.append("pilot ingress profile is malformed")
    return errors


def run(args) -> int:
    points = json.loads(args.points.read_text())
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    done = recorded(output)
    config = {"PORT1_RX_CORE": args.port1_rx_core}
    for p in points:
        directory = point_dir(output, p)
        relative = str(directory.relative_to(output))
        if relative in done:
            if p["block"].startswith("pilot-") and done[relative] != 0:
                raise SystemExit("pilot failed previously; preserve this attempt and use a new output directory")
            continue
        if "PORT1_RX_CORE" in p["environment"].values() and not args.port1_rx_core:
            print(f"STOP before {relative}: --port1-rx-core is required for {p['block']}",
                  flush=True)
            return 3
        if p["manual"] and p["block"] not in args.accept_manual:
            print(f"STOP before {relative}: manual step for {p['block']}: {p['manual']}; "
                  f"rerun with --accept-manual {p['block']} once it is in place", flush=True)
            return 3
        binary = args.binaries / f"onvm_mgr_combined.{p['build']}"
        command = [sys.executable, str(ROOT / "bench/paper/run_point.py"),
                   "--variant", p["variant"], "--frame-size", str(p["frame_size"]),
                   "--offered-pps", str(p["offered_pps"]), "--duration", str(args.duration),
                   "--repetition", str(p["repetition"]), "--load-label", p["block"],
                   "--output", str(directory)]
        env = point_environment(p, args.inputs, args.binaries, config)
        if args.dry_run:
            print(json.dumps({"directory": relative, "command": command,
                              "environment": {k: v for k, v in env.items()
                                              if k.startswith(("BENCH_", "AFXDP_"))}}))
            continue
        if not binary.exists():
            raise SystemExit(f"missing manager build {binary}")
        log_path = directory.with_suffix(".log")
        if directory.exists() or log_path.exists():
            raise SystemExit("inspect the unrecorded attempt before resuming: " + relative)
        sys.path.insert(0, str(ROOT / "bench/review"))
        from runtime_cleanup import clean_point, ensure_capacity
        ensure_capacity()
        directory.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("x") as log:
            status = subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT).returncode
        cleanup = clean_point(directory, ROOT / "bench/results")
        errors = []
        if status == 0 and p["block"].startswith("pilot-"):
            errors = pilot_errors(directory, p, env)
            if errors:
                status = 1
        (directory / "raw").mkdir(parents=True, exist_ok=True)
        (directory / "raw/p2-point.json").write_text(json.dumps(
            dict(p, status=status, binary=str(binary), cleanup=cleanup, pilot_errors=errors), indent=2) + "\n")
        with (output / "progress.jsonl").open("a") as stream:
            stream.write(json.dumps({"directory": relative, "status": status}) + "\n")
        if any(entry["status"] not in ("removed", "absent") for entry in cleanup):
            raise SystemExit("runtime state still active after " + relative)
        if status != 0 and (p["block"].startswith("pilot-") or not args.continue_on_failure):
            print("point failed: " + relative, flush=True)
            return status
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan")
    plan.add_argument("--phase", required=True, choices=("pilot", "A", "B", "C"))
    plan.add_argument("--knees", type=Path,
                      help='JSON {variant: {"64": Mpps, ...}}; phase A: extra control '
                           'rates (lists), phase C: the O2A knee per size')
    plan.add_argument("--builds", action="store_true", help="print the build flag table")
    go = sub.add_parser("run")
    go.add_argument("--points", type=Path, required=True)
    go.add_argument("--inputs", type=Path, required=True,
                    help="frozen campaign inputs (paired.env, standalone.env, "
                         "bench_capacitygen, af_xdp_kern.o)")
    go.add_argument("--binaries", type=Path, required=True,
                    help="directory of onvm_mgr_combined.<build label>")
    go.add_argument("--output", type=Path, required=True)
    go.add_argument("--duration", type=int, default=30)
    go.add_argument("--hardware-lock", type=Path,
                    help="existing shared bench/results/.paper-hardware.lock (required for live runs)")
    go.add_argument("--port1-rx-core",
                    help="CPU of the Port 1 RX thread, read from a phase A manager.log "
                         "core plan; required for the I5 block")
    go.add_argument("--accept-manual", nargs="*", default=[])
    go.add_argument("--continue-on-failure", action="store_true")
    go.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "plan":
        if args.builds:
            print(json.dumps(BUILD_FLAGS, indent=1))
            return 0
        knees = json.loads(args.knees.read_text()) if args.knees else None
        print(json.dumps(plan_phase(args.phase, knees), indent=1))
        return 0
    if args.dry_run:
        return run(args)
    if os.geteuid() != 0:
        go.error("hardware points need root (or use --dry-run)")
    if args.hardware_lock is None or args.hardware_lock.name != ".paper-hardware.lock":
        go.error("--hardware-lock must point to the existing shared benchmark hardware lock")
    try:
        lock = args.hardware_lock.open("rb")
    except OSError as exc:
        go.error(f"unable to open shared benchmark hardware lock: {exc}")
    with lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            go.error("another campaign owns the shared benchmark hardware lock")
        return run(args)


if __name__ == "__main__":
    sys.exit(main())
