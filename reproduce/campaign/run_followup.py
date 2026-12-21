#!/usr/bin/env python3
"""Run E3 or E4 hardware points through the existing XPM controller."""
import argparse
import json
import math
import os
from pathlib import Path
import random
import signal
import statistics
import subprocess
import sys

from run_e1 import CAMPAIGN, HARNESS, RESULTS, env_for, gate_memory, read, validate_idle_host, write

sys.path.insert(0, str(HARNESS / "bench/review"))
import ndrpdr as ndr
from metadata import parse_env
from run_point import verify_restoration
from runtime_cleanup import clean_point

BASE = RESULTS / "p5-deployment"
from paths import INGRESS as P0, hardware_lock
P2 = P0 / "bench/results/p0-resume"
VARIANT = "zero_copy_ipc_o2a"

class Series:
    def __init__(self, output, inputs, profile, settings):
        self.output = output
        output.mkdir()
        self.environment = env_for(parse_env(profile))
        self.config = parse_env(profile)
        for key in ("BENCH_XDP_PASS", "BENCH_CHANNEL_OVERRIDES", "BENCH_GEN_PROMISCUOUS"):
            self.environment.pop(key, None)
        self.environment.update(BENCH_CONFIG=str(profile), BENCH_CAPACITY_GENERATOR=str(inputs / "bench_capacitygen"),
                                BENCH_MANAGER_BINARY=str(inputs / "onvm_mgr_combined"),
                                BENCH_BPF_OBJECT=str(inputs / "af_xdp_kern.o"))
        self.rows = []
        self.settings = settings
        self.artifacts = {}
        self.freeze(profile, inputs / "onvm_mgr_combined", inputs / "af_xdp_kern.o",
                    inputs / "bench_capacitygen", HARNESS / "bench/paper/run_point.py",
                    HARNESS / "bench/paper/measure_point.py")
        self.flush()

    def freeze(self, *paths):
        for path in paths:
            self.artifacts[str(path)] = ndr.digest(path)
        write(self.output / "manifest.json", dict(settings=self.settings, artifacts=self.artifacts,
              kernel=os.uname().release, environment={k: v for k, v in self.environment.items() if k.startswith("BENCH_")}))

    def flush(self):
        write(self.output / "runs.json", self.rows)

    def point(self, variant, size, rate, duration, label, repeat, extra=None, chain=None,
              capture_fault=False):
        if ndr.STOP:
            raise ndr.StopRequested("Stopped between test points")
        gate_memory()
        validate_idle_host(self.config, self.environment)
        directory = self.output / f"{len(self.rows)+1:03d}-{label}-b{size}-{rate}-r{repeat}"
        directory.mkdir()
        local = self.environment | (extra or {})
        row = dict(path=str(directory), variant=variant, size=size, rate=rate, duration=duration,
                   label=label, repeat=repeat, started_utc=ndr.now(), status="running", env=extra)
        self.rows.append(row)
        self.flush()
        argv = [sys.executable, str(HARNESS / "bench/paper/run_point.py"), "--variant", variant,
                "--frame-size", str(size), "--offered-pps", str(rate), "--duration", str(duration),
                "--repetition", str(repeat), "--load-label", label, "--output", str(directory)]
        print(ndr.now(), "START", directory.name, flush=True)
        with (directory / "point.log").open("w") as stream:
            done = subprocess.run(argv, stdout=stream, stderr=subprocess.STDOUT, env=local)
        try:
            has_snapshot = (directory / "raw/state").is_dir()
            if has_snapshot:
                verify_restoration(directory, variant)
            cleanup = clean_point(directory, RESULTS)
            write(directory / "cleanup-followup.json", cleanup)
            if any(entry["status"] not in ("removed", "absent") for entry in cleanup):
                raise RuntimeError("Refusing to continue after an unsafe runtime cleanup")
            summary = directory / ("point.json" if done.returncode == 0 else "measurement-summary.json")
            result = read(summary)
            row["evidence_sha256"] = ndr.digest(summary)
            row["evidence_file"] = summary.name
            row["result"] = result
            row["returncode"] = done.returncode
            issues = set(result.get("errors", []))
            if capture_fault:
                if not has_snapshot:
                    raise RuntimeError("Fault trial has no host restoration snapshot")
                row.update(status="fault-captured", cleanup_verified=True)
                print(ndr.now(), "CAPTURED", directory.name, flush=True)
                return result
            modeled_issues = issues
            if variant == "independent_concurrent":
                prefixes = ("native: ", "onvm: ")
                modeled_issues = {issue.split(": ", 1)[1] if issue.startswith(prefixes) else issue
                                  for issue in issues}
            if modeled_issues and not modeled_issues <= ndr.SOURCE_ERRORS:
                raise RuntimeError(f"Benchmark audit failed: {issues}")
            if issues or not result["generator_rate_pass"]:
                row["status"] = "source_censored"
                raise ndr.SourceCensored(str(directory))
            if done.returncode or not result["correctness_pass"] or not result["cleanup_verified"]:
                raise RuntimeError("Benchmark correctness or restoration failed")
            row["status"] = "valid"
            print(ndr.now(), "DONE", directory.name, flush=True)
            if chain:
                return result["chains"][chain] | {
                    "correctness_pass": result["correctness_pass"],
                    "generator_rate_pass": result["generator_rate_pass"],
                    "cleanup_verified": result["cleanup_verified"],
                }
            return result
        except ndr.SourceCensored:
            raise
        except Exception as error:
            row.update(status="invalid", error=str(error))
            raise
        finally:
            self.flush()

    def diagnostic(self, *args, **kwargs):
        try:
            return self.point(*args, **kwargs)
        except ndr.SourceCensored:
            return None

    def pdr(self, variant, size, seed, label, extra=None, chain=None):
        cap = math.floor(1e11 / ((size + 20) * 8))
        def survey(rate):
            return ndr.survey_majority(
                lambda rep: self.point(variant, size, rate, 5, f"{label}-survey", rep, extra, chain), .1
            )

        bounds = ndr.search(survey, seed, cap, .1)
        if bounds["passing_pps"] is None:
            raise RuntimeError(f"No PDR survey passes in {label}")
        rate = max(1000, int(bounds["passing_pps"] * .98))
        attempts = []
        for attempt in range(13):
            points = []
            for rep in range(1, 6):
                try:
                    point = self.point(variant, size, rate, 30, f"{label}-confirm{attempt}", rep, extra, chain)
                except ndr.SourceCensored:
                    break
                points.append(point)
                if point["loss_pct"] > .1:
                    break
            attempts.append(dict(rate=rate, points=points))
            if len(points) == 5 and all(point["loss_pct"] <= .1 for point in points):
                value = dict(target_pps=rate, offered_pps=round(1e6 * statistics.median(p["offered_mpps"] for p in points)),
                             delivered_mpps=statistics.median(p["rx_mpps"] for p in points),
                             attempts=attempts, survey=bounds)
                write(self.output / f"{label}-pdr.json", value)
                return value
            rate = max(1000, int(rate * .95))
        raise RuntimeError(f"Could not confirm five PDR repeats in {label}")

def e3(output, size_list):
    inputs = BASE / "inputs"
    # Keep core 22 reserved in both layouts. One launch uses it for the egress IRQ.
    old = (inputs / "paired.env").read_text()
    out_profile = output.parent / "paired-e3.env"
    frozen = old.replace("DUT_BENCH_CPUS=23-31", "DUT_BENCH_CPUS=22-31").replace(
        "GEN_BENCH_CPUS=1-22", "GEN_BENCH_CPUS=1-21").replace(
        "BENCH_GEN_MASTER_CORE=22", "BENCH_GEN_MASTER_CORE=21")
    if out_profile.exists() and out_profile.read_text() != frozen:
        raise RuntimeError("E3 profile changed")
    out_profile.write_text(frozen)
    scope = dict(task="E3", sizes=size_list, release_anchors=True, matched_dut_budget="22-31",
                 matched_generator_budget="1-21", generator_master=21,
                 generator_tx_worker_moved="Q5 CPU21 to CPU15 on NUMA node 1 in both layouts",
                 shared="23 ingress, 23 egress",
                 split="23 ingress, 22 egress", classifier="xdp_sock_prog",
                 timing_proxy="Per-queue sampled accepted TX batches and preceding software enqueue gaps")
    run = Series(output, inputs, out_profile, scope)
    profile_manager = P0 / "bin/onvm_mgr_combined.ingress"
    release_manager = P0 / "bin/onvm_mgr_combined.default"
    generator_tree = output.parent / "generator-build"
    control = generator_tree / "regular-control/bench_capacitygen"
    pacing_binaries = {label: generator_tree / label / "bench_capacitygen"
                       for label in ("regular", "burst4", "burst8", "burst16", "burst32")}
    bpf = P2 / "inputs/af_xdp_kern.o"
    run.freeze(profile_manager, release_manager, control, *pacing_binaries.values(), bpf,
               P0 / "examples/simple_forward/build/simple_forward", P0 / "examples/bridge/build/bridge",
               generator_tree / "bench/generator/capacitygen/main.c", Path(__file__))
    shared = dict(BENCH_DUT_LCORES="23-31", BENCH_DUT_DPDK_IRQ_CPU="23", BENCH_DUT_AF_XDP_IRQ_CPU="23",
                  BENCH_CAPACITY_GENERATOR=str(control), BENCH_MANAGER_BINARY=str(release_manager),
                  BENCH_BPF_OBJECT=str(bpf), BENCH_IMPLEMENTATION_ROOT=str(P0))
    split = shared | dict(BENCH_DUT_AF_XDP_IRQ_CPU="22")
    instruments = dict(BENCH_MANAGER_BINARY=str(profile_manager), BENCH_BPF_OBJECT=str(bpf),
        BENCH_NIC_SERIES="1", BENCH_NIC_SERIES_INTERVAL_MS="100", BENCH_RX_SERIES="1",
        BENCH_RX_SERIES_INTERVAL_MS="10", AFXDP_PROFILE_INGRESS_CPU="23",
        BENCH_IMPLEMENTATION_ROOT=str(P0))
    rng = random.Random(312019)
    for placement, setting in (("shared", shared), ("split", split)):
        result = run.point(VARIANT, 128, 100_000, 5, f"qualification-{placement}", 1, setting | instruments)
        if result["loss_pct"] != 0:
            raise RuntimeError(f"E3 qualification observed loss in {placement}")
    for size in size_list:
        anchor = run.pdr(VARIANT, size, 3_300_000, f"shared-{size}", shared)
        ppm = anchor["offered_pps"]
        run.pdr(VARIANT, size, ppm, f"split-{size}", split)
        rates = set(round(ppm * fraction) for fraction in (.8, .9, .95, 1, 1.05))
        if size == 128:
            rates.update((3_200_000, 3_500_000))
        # One pass around PDR is a survey, with additional replication for the two
        # decisive 128-byte anchor rates. Release/instrumented comparison at 80%.
        combos = [(label, profile, rate) for label, profile in (("shared", shared), ("split", split))
                  for rate in rates]
        rng.shuffle(combos)
        for label, setting, rate in combos:
            run.diagnostic(VARIANT, size, rate, 5, f"survey-{label}", 1, setting | instruments)
        for rep in range(1, 4):
            controls = [("release-overhead", shared), ("instrumented-overhead", shared | instruments)]
            rng.shuffle(controls)
            for label, extra in controls:
                run.diagnostic(VARIANT, size, round(ppm * .8), 30, label, rep, extra)
            decisive = [(label, profile, rate) for label, profile in (("shared", shared), ("split", split))
                        for rate in ((3_200_000, 3_500_000) if size == 128 else (ppm,))]
            rng.shuffle(decisive)
            for label, profile, rate in decisive:
                run.diagnostic(VARIANT, size, rate, 30, f"confirm-{label}", rep, profile | instruments)
            if size == 128:
                for label, profile in (("shared", shared), ("split", split)):
                    run.diagnostic(VARIANT, size, 3_500_000, 30, f"release-high-{label}", rep, profile)
                pacing = list(pacing_binaries.items())
                rng.shuffle(pacing)
                for label, binary in pacing:
                    run.diagnostic(VARIANT, size, 3_500_000, 30, f"pacing-{label}", rep,
                              shared | instruments | dict(BENCH_CAPACITY_GENERATOR=str(binary)))
                run.diagnostic(VARIANT, size, 3_500_000, 30, "pacing-shape-control", rep, shared | instruments)
        if size == 128:
            pacing_trials = {mode: [r for r in run.rows if r["status"] == "valid"
                             and r["label"] == f"pacing-{mode}"] for mode in pacing_binaries}
            traffic = lambda trials: [r["result"]["loss_pct"] for r in trials]
            regular = traffic(pacing_trials["regular"])
            treatment = next((mode for mode in ("burst4", "burst8", "burst16", "burst32")
                              if len(pacing_trials[mode]) == 3 and max(traffic(pacing_trials[mode])) <= .1), None)
            if treatment and len(regular) == 3 and min(regular) > .1:
                for mode in ("regular", treatment):
                    run.pdr(VARIANT, size, 3_500_000, f"pacing-pdr-{mode}",
                            shared | instruments | {"BENCH_CAPACITY_GENERATOR": str(pacing_binaries[mode])})
    censored = [r["path"] for r in run.rows if r["status"] == "source_censored" and "survey" not in r["label"]]
    write(output / "complete.json", dict(status="source-censored" if censored else
      "complete-matched-irq-and-supported-pacing", source_censored_diagnostics=censored))
    if censored:
        raise RuntimeError("Uncensored fixed-rate E3 measurements are missing")

def e4(output):
    inputs = BASE / "inputs-e3split"
    scope = dict(task="E4", frames=64, reference="five fresh 30 s confirmations in this layout",
                 treatment="independent chains singly and concurrently at 25,50,75,90 percent",
                 asymmetric="both 90%-25% placements matched to the corresponding solo controls")
    run = Series(output, inputs, inputs / "paired.env", scope)
    split = dict(BENCH_DUT_AF_XDP_IRQ_CPU="23", BENCH_DUT_DPDK_IRQ_CPU="22", BENCH_E3_ONVM_TX_CPU="14")
    anchors = {}
    # The runner chooses independent generator affinities, even for a solo case.
    for chain in ("native", "onvm"):
        anchors[chain] = run.pdr("independent_concurrent", 64, 3_300_000, f"split-solo-{chain}",
            split | dict(BENCH_CONCURRENT_ACTIVE=chain), chain=chain)
    rng = random.Random(412019)
    for rep in range(1, 4):
        fractions = [.25, .50, .75, .90]
        rng.shuffle(fractions)
        for fraction in fractions:
            native, onvm = (round(anchors[chain]["offered_pps"] * fraction) for chain in ("native", "onvm"))
            order = ["native", "onvm", "both"]
            rng.shuffle(order)
            for active in order:
                run.diagnostic("independent_concurrent", 64, native, 30,
                               f"{active}-{round(100*fraction)}pct", rep,
                               split | dict(BENCH_CONCURRENT_ACTIVE=active, BENCH_CONCURRENT_ONVM_PPS=str(onvm)))
        asymmetric = [(90, 25), (25, 90)]
        rng.shuffle(asymmetric)
        for native_fraction, onvm_fraction in asymmetric:
            native = round(anchors["native"]["offered_pps"] * native_fraction/100)
            onvm = round(anchors["onvm"]["offered_pps"] * onvm_fraction/100)
            run.diagnostic("independent_concurrent", 64, native, 30,
                           f"both-native{native_fraction}-onvm{onvm_fraction}pct", rep,
                           split | dict(BENCH_CONCURRENT_ACTIVE="both", BENCH_CONCURRENT_ONVM_PPS=str(onvm)))
    censored = [r["path"] for r in run.rows if r["status"] == "source_censored"
                and r["label"].endswith("pct")]
    write(output / "complete.json", dict(status="source-censored" if censored else "complete",
                                         anchors=anchors, source_censored_conditions=censored))
    if censored:
        raise RuntimeError("Uncensored fixed-rate E4 measurements are missing")

def handoff(mode):
    # The crossing audit reads this toggle and checks copied bytes or transferred
    # frames. The separate historical copy audit is only for ONVM-only traffic.
    return {"BENCH_CROSSING_COPY": str(int(mode == "copy")), "BENCH_REQUIRE_ZERO_COPY_AUDIT": "1"}

def paired_copy_pdr(run, variant, size, seed, rng):
    """Survey each mode, then interleave the independent confirmation points."""
    modes = ["copy", "transfer"]
    rng.shuffle(modes)
    limit = math.floor(1e11 / ((size + 20) * 8))
    surveys = {}
    rates = {}
    for mode in modes:
        def survey(rate):
            return ndr.survey_majority(
                lambda rep: run.point(variant, size, rate, 5, f"{mode}-{size}-survey", rep, handoff(mode)), .1
            )
        bounds = surveys[mode] = ndr.search(survey, seed, limit, .1)
        if bounds["passing_pps"] is None:
            raise RuntimeError(f"No passing {mode} survey at {size} bytes")
        rates[mode] = int(.98 * bounds["passing_pps"])
    passes = {}
    attempts = {mode: [] for mode in modes}
    for iteration in range(13):
        waiting = [mode for mode in modes if mode not in passes]
        group = {mode: [] for mode in waiting}
        failed = {}
        for repeat in range(1, 6):
            rng.shuffle(waiting)
            for mode in waiting:
                if mode in failed:
                    continue
                try:
                    point = run.point(variant, size, rates[mode], 30,
                        f"{mode}-{size}-confirm{iteration}", repeat, handoff(mode))
                except ndr.SourceCensored:
                    failed[mode] = .80
                    continue
                group[mode].append(point)
                if point["loss_pct"] > .1:
                    failed[mode] = .95
        for mode, points in group.items():
            attempts[mode].append(dict(rate_pps=rates[mode], records=points))
            if len(points) == 5 and mode not in failed:
                passes[mode] = dict(target_pps=rates[mode], survey=surveys[mode], attempts=attempts[mode],
                    offered_pps=round(1e6 * statistics.median(p["offered_mpps"] for p in points)),
                    delivered_mpps=statistics.median(p["rx_mpps"] for p in points))
            else:
                rates[mode] = max(1000, int(rates[mode] * failed[mode]))
        if len(passes) == len(modes):
            write(run.output / f"copy-transfer-{size}-pdr.json", passes)
            return passes
    raise RuntimeError(f"Could not confirm both modes at {size} bytes")

def e5(output):
    inputs = BASE / "inputs"
    run = Series(output, inputs, inputs / "paired.env", dict(task="E5",
        reuse="archived matched common-load 64/1024/1518 B and confirmed PDR at 1024 B",
        new_pdr_sizes=[64, 128, 256, 512, 1518], new_common_load_sizes=[64, 128, 256, 512],
        residence_diagnostics="two matched paired blocks, 85% of the lower release PDR at 64, 128 and 1518 B",
        reverse_direction="three A2O common-load blocks at 64 and 1518 B"))
    profiled = P0 / "bin/onvm_mgr_combined.ingress"
    profiled_bpf = P2 / "inputs/af_xdp_kern.o"
    run.freeze(profiled, profiled_bpf)
    profile = dict(BENCH_MANAGER_BINARY=str(profiled), BENCH_BPF_OBJECT=str(profiled_bpf),
                   BENCH_IMPLEMENTATION_ROOT=str(P0), BENCH_NIC_SERIES="1",
                   BENCH_NIC_SERIES_INTERVAL_MS="100", AFXDP_PROFILE_INGRESS_CPU="23")
    rng = random.Random(512019)
    for size in (128, 1518, 64, 256, 512):
        modes = ["copy", "transfer"]
        rng.shuffle(modes)
        pdr = paired_copy_pdr(run, VARIANT, size, 2_950_000, rng)
        if size in (64, 128, 256, 512):
            rate = min(1_200_000, round(.6 * min(value["offered_pps"] for value in pdr.values())))
            for rep in range(1, 6):
                rng.shuffle(modes)
                for mode in modes:
                    run.point(VARIANT, size, rate, 30, f"common-{mode}", rep, handoff(mode))
        if size in (64, 128, 1518):
            rate = round(.85 * min(value["offered_pps"] for value in pdr.values()))
            for rep in range(1, 3):
                rng.shuffle(modes)
                for mode in modes:
                    run.diagnostic(VARIANT, size, rate, 30, f"residence-{mode}", rep,
                                   handoff(mode) | profile)
    for size in (64, 1518):
        modes = ["copy", "transfer"]
        for rep in range(1, 4):
            rng.shuffle(modes)
            for mode in modes:
                run.diagnostic("zero_copy_ipc_a2o", size, 1_200_000, 30,
                               f"a2o-common-{mode}", rep, handoff(mode))
    censored = [r["path"] for r in run.rows if r["status"] == "source_censored"
                and r["label"].startswith(("residence-", "a2o-common-"))]
    write(output / "complete.json", dict(status="matched-forwarding-complete",
        scope="residence diagnostics use a separate profiling build; A2O evidence is common-load only",
        source_censored_diagnostics=censored))

def m1(output):
    protocol_path = output.parent / "heldout-protocol.json"
    if not protocol_path.exists():
        protocol_path = Path(__file__).resolve().parents[1] / "inputs/heldout-protocol.json"
    protocol = read(protocol_path)
    inputs = RESULTS / "paper-followups-20261214/e3-spin-0/inputs"
    run = Series(output, inputs, inputs / "standalone.env", dict(task="M1", protocol=protocol))
    run.freeze(protocol_path, Path(__file__))
    size = protocol["frame_bytes_including_fcs"]
    variant = "combined_manager_native_only"
    opts = dict(BENCH_NF_SPIN_INDEX=str(protocol["perturbed_native_nf_zero_based"]),
                BENCH_NATIVE_NFS=str(protocol["native_nfs"]))
    reference = run.pdr(variant, size, 3_500_000, "native-baseline",
                        opts | {"BENCH_NF_SPIN_NS": "0"})
    baseline = reference["delivered_mpps"]
    predictions = {}
    for work in protocol["spin_ns_heldout"]:
        h1 = protocol["h1_absolute"]
        predictions[work] = dict(constant=baseline,
            h1=min(h1["other_capacity_mpps"], 1000/(h1["nf_demand_ns"] + work)),
            h2=min(baseline, 1000/(protocol["h2"]["nf_demand_ns"] + work)),
            h3=min(baseline, 1000/(protocol["h3"]["nf_demand_ns"] + work)))
    write(output / "heldout-predictions.json", dict(baseline=baseline,
        protocol_sha256=ndr.digest(protocol_path), predictions=predictions))
    rows = []
    for work, hypotheses in predictions.items():
        observed = run.pdr(variant, size, int(max(hypotheses["h3"], 1) * 1e6), f"native-spin-{work}",
                           opts | {"BENCH_NF_SPIN_NS": str(work)})
        for name, predicted in hypotheses.items():
            rows.append(dict(spin_ns=work, model=name, predicted_mpps=predicted,
                actual_median_mpps=observed["delivered_mpps"],
                prediction_relative_error_pct=100*(observed["delivered_mpps"]/predicted-1)))
        write(output / "heldout-results.json", rows)
    write(output / "complete.json", dict(status="heldout-1024-complete", count=len(rows)))

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=("e3", "e4", "e5", "m1"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sizes", nargs="+", type=int, default=(128, 64, 1024), choices=(64,128,1024))
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("The existing hardware harness requires root")
    os.sched_setaffinity(0, {0})
    os.environ.update(GIT_CONFIG_COUNT="2", GIT_CONFIG_KEY_0="safe.directory",
                      GIT_CONFIG_VALUE_0=str(HARNESS), GIT_CONFIG_KEY_1="safe.directory",
                      GIT_CONFIG_VALUE_1=str(P0))
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, ndr.stop)
    output = args.output.resolve()
    if CAMPAIGN not in output.parents:
        parser.error("Output must be inside this campaign")
    with hardware_lock():
        output.parent.mkdir(parents=True, exist_ok=True)
        if args.task == "e3":
            e3(output, args.sizes)
        elif args.task == "e4":
            e4(output)
        elif args.task == "e5":
            e5(output)
        else:
            m1(output)

if __name__ == "__main__":
    main()
