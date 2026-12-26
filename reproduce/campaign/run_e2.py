#!/usr/bin/env python3
"""Use the inherited P4 harness for an interleaved same-session comparison."""
import argparse
import json
import math
import os
from pathlib import Path
import random
import re
import signal
import statistics
import subprocess
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paths import ADAPTER as REPO, HARNESS as XPM, P4_INPUTS, RESULTS, hardware_lock

ORIGINAL = RESULTS / "p5-deployment/inputs/paired.env"
sys.path.insert(0, str(REPO / "bench/review"))
import adapter_campaign as ac
import ndrpdr as ndr

SIZES = (64, 128, 1024, 1518)
FINE_SIZES = (112, 120, 127, 128, 129, 136, 160)
PROFILES = ("xpm-redirect", "xpm-classifier", "adapter-dedicated", "adapter-fused")
SEEDS = {
    "xpm-redirect": (3.62, 3.20, 3.58, 3.68),
    "xpm-classifier": (2.83, 2.85, 2.80, 2.80),
    "adapter-dedicated": (3.43, 2.34, 3.39, 3.43),
    "adapter-fused": (3.43, 2.28, 3.39, 3.46),
}

def original_plan(plan):
    return plan | {"kind": "xpm-o2a"} if plan["kind"].startswith("xpm-") else plan

def successful(records):
    return len(records) == 5 and all(r["classification"] == "valid" and
                                       ndr.loss_pass(r["result"], .1) for r in records)

def record_invalid(output, state, explanation):
    current = state.get("current") or {}
    relative = current.get("directory")
    failed = output / relative
    evidence = failed / "preflight-failure.json" if explanation.startswith("Git") else failed / "shutdown-failure.json"
    ndr.save(evidence, dict(reason=explanation, original_log_sha256=ndr.digest(failed.with_suffix(".log")),
                            current=current))
    state["points"].append(dict(identity=["invalid-attempt", relative], relative=relative,
        classification="invalid", returncode=128 if explanation.startswith("Git") else 1,
        evidence_file=evidence.name, evidence_sha256=ndr.digest(evidence)))
    state["current"] = None
    ndr.save(output / "campaign-status.json", state)

def record_slow_stop(output, state, restore_check):
    current = state.get("current") or {}
    relative = current.get("directory")
    if not relative:
        return False
    failed = output / relative
    log = failed.with_suffix(".log")
    if not log.exists() or "did not stop gracefully" not in log.read_text():
        return False
    restore_check(failed, current["plan"]["variant"])
    cleanup = json.loads((failed / "raw/runtime-cleanup.json").read_text())
    if any(item["status"] not in ("removed", "absent") for item in cleanup):
        raise RuntimeError("Adapter runtime cleanup failed after slow shutdown")
    record_invalid(output, state, "Adapter NF exceeded graceful shutdown deadline; host restoration verified")
    return True

def record_runtime_exit(output, state, restore_check, kernel_record):
    current = state.get("current") or {}
    relative = current.get("directory")
    if state["status"] != "stopped" or not relative:
        raise RuntimeError("No stopped runtime trial to record")
    failed = output / relative
    attempt_log = failed.with_suffix(".log")
    manager_pid = int((failed / "raw/manager.pid").read_text())
    if f"DUT PID {manager_pid} exited during measurement" not in attempt_log.read_text():
        raise RuntimeError("The harness does not identify an early manager exit")
    event = kernel_record.read_text()
    committed = current["plan"]
    if not re.search(r"\blcore-slave-\d+\[\d+\]: segfault\b", event) or "in onvm_mgr[" not in event:
        raise RuntimeError("The kernel record does not confirm the diagnosed adapter fault")
    restore_check(failed, committed["variant"])
    cleanup = json.loads((failed / "raw/runtime-cleanup.json").read_text())
    if any(entry["status"] not in ("removed", "absent") for entry in cleanup):
        raise RuntimeError("Runtime cleanup after the adapter exit requires intervention")
    identity = [committed["kind"], committed["length"], committed["variant"], current["frame_size"],
                current["rate_pps"], current["duration"], current["phase"], current["repetition"]]
    audit = failed / "runtime-exit.json"
    ndr.save(audit, dict(reason="Adapter manager exited before finishing the trial; kernel recorded a userspace segfault",
        attempt_log_sha256=ndr.digest(attempt_log), kernel_record_sha256=ndr.digest(kernel_record),
        manager_pid=manager_pid, current=current, restoration_verified=True))
    state["points"].append(dict(identity=identity, relative=relative, classification="runtime_failure",
        returncode=1, evidence_file=audit.name, evidence_sha256=ndr.digest(audit), result={}))
    state["current"] = None
    ndr.save(output / "campaign-status.json", state)

class Comparison(ac.AdapterCampaign):
    def prepare(self):
        value = super().prepare()
        for name in ("af_xdp_kern.o", "onvm_mgr_combined", "bench_capacitygen"):
            if ndr.digest(P4_INPUTS / name) != ndr.digest(self.inputs / name):
                raise RuntimeError(f"Current executable differs from archived redirect input: {name}")
        plans = value["protocol"]["plans"]
        xpm = next(p for p in plans if p["kind"] == "xpm-o2a")
        value["protocol"].update(experiment="E2-same-session-policy", session=getattr(self.args, "session", 0), plans=[
            xpm | {"kind": "xpm-redirect", "xdp_prog": "xdp_redirect_prog"},
            xpm | {"kind": "xpm-classifier", "xdp_prog": "xdp_sock_prog"},
            *(p for p in plans if p["kind"] != "xpm-o2a"),
        ], frame_sizes_including_fcs=list(self.args.sizes),
          order="randomized systems within frame size, interleaved confirmations and common-load repeats",
          latency="five repeats at one common offered rate, 50% of the smallest confirmed PDR per size",
          classifier_adapter_blocker="DPDK 20.05 AF_XDP vdev launcher exposes the libbpf default program only",
          profile_seeds_mpps=SEEDS, matching_scope="same queue, path, four logical stages, generator, and CPU budget",
          confirmation="Five valid 30-second trials per offered rate; replace censored trials up to twice per repeat. "
                       "Repeat one marginal group at the same rate. Record every result, valid and passing trial counts; "
                       "all five must pass to confirm.")
        ndr.save(self.manifest_path, value)
        return value

    def environment(self, plan):
        env = super().environment(original_plan(plan))
        env["BENCH_ISOLATE_IRQS"] = "0"
        if "xdp_prog" in plan:
            env["BENCH_XDP_PROG"] = plan["xdp_prog"]
        return env

    def validate_execution(self, output, plan):
        records = super().validate_execution(output, original_plan(plan))
        if "xdp_prog" in plan:
            log = (output / "raw/manager.log").read_text()
            if not any(plan["xdp_prog"] in line and "section:" in line for line in log.splitlines()):
                raise RuntimeError("Actual XPM BPF section readback missing")
        return records

    def point(self, variant, size, rate, duration, phase, rep):
        for attempt in range(4):
            try:
                return super().point(variant, size, rate, duration, phase, rep)
            except RuntimeError:
                if not record_slow_stop(self.base, self.state, self.restore_check):
                    raise
                print(ndr.now(), "INVALID slow shutdown; cleanup complete", flush=True)
                if attempt == 3:
                    raise RuntimeError("Four audited-shutdown attempts failed in one E2 point")

    def take_qual(self, plan, size):
        stop = threading.Event()
        observed = {}
        def watcher():
            outside_port = "enp129s0f1np1"
            while not stop.wait(0.1):
                current = self.state.get("current") or {}
                if current.get("plan") != plan or current.get("phase") != "qualification":
                    continue
                relative = current["directory"]
                if relative in observed:
                    continue
                listing = subprocess.run(["bpftool", "-j", "net", "show", "dev", outside_port],
                                         capture_output=True, text=True)
                if listing.returncode != 0:
                    continue
                programs = json.loads(listing.stdout)[0].get("xdp", [])
                if not programs:
                    continue
                captures = []
                for program in programs:
                    program_id = str(program["id"])
                    for command in (("show", "id", program_id), ("dump", "xlated", "id", program_id)):
                        probe = subprocess.run(["bpftool", "prog", *command], capture_output=True, text=True)
                        captures.append(dict(command=command, output=probe.stdout, returncode=probe.returncode))
                observed[relative] = captures
        thread = threading.Thread(target=watcher, daemon=True)
        thread.start()
        try:
            record = self.point(plan["variant"], size, 100_000, 5, "qualification", 1)
        finally:
            stop.set()
            thread.join(timeout=3)
        if record["classification"] != "valid" or not ndr.loss_pass(record["result"], 0):
            raise RuntimeError("E2 qualification failed")
        policy_path = self.base / record["relative"] / "raw/e2-live-bpf.json"
        if record["relative"] in observed:
            ndr.save(policy_path, observed[record["relative"]])
        if not policy_path.exists():
            raise RuntimeError("Unable to identify live attachment on ingress")
        return record

    def run(self):
        plans = {p["kind"]: p for p in self.manifest["protocol"]["plans"]}
        for kind in PROFILES:
            plan = self.active_plan = plans[kind]
            for size in (64, 1518):
                self.take_qual(plan, size)
        if self.args.qualify_only:
            self.state.update(status="qualified", current=None)
            self.flush()
            return
        for size in self.args.sizes:
            self.run_size(size, plans)
        self.state.update(status="complete", current=None, completed_utc=ndr.now())
        self.flush()

    def run_size(self, size, plans):
        pending = [kind for kind in PROFILES if f"{kind}/{size}" not in self.state["cases"]]
        if not pending:
            return
        if len(pending) != len(PROFILES):
            raise RuntimeError("Partially committed E2 size needs review before resuming")
        rng = random.Random(212019 + size + 1000 * getattr(self.args, "session", 0))
        rates = {}
        surveys = {}
        order = list(PROFILES)
        rng.shuffle(order)
        for kind in order:
            plan = self.active_plan = plans[kind]
            seed = round(SEEDS[kind][SIZES.index(size)] * 1e6)
            cap = math.floor(1e11 / ((size + 20) * 8))
            survey = ndr.search(lambda rate: self.survey(plan["variant"], size, rate, .1), seed, cap, .1)
            surveys[kind] = survey
            rate = survey["passing_pps"]
            if rate is None:
                raise RuntimeError(f"No valid survey at {kind}, {size} B")
            rates[kind] = max(1000, int(rate * .98))
        finished = {}
        trials = {kind: [] for kind in PROFILES}
        repeated_rates = {kind: set() for kind in PROFILES}
        for attempt in range(26):
            active = [kind for kind in order if kind not in finished]
            if not active:
                break
            groups = {kind: [] for kind in active}
            observed = {kind: [] for kind in active}
            for rep in range(1, 6):
                rng.shuffle(active)
                for kind in active:
                    plan = self.active_plan = plans[kind]
                    def measure(retry):
                        phase = f'e2-pdr-{attempt}' if retry == 0 else f'e2-pdr-{attempt}-source-retry{retry}'
                        return self.point(plan["variant"], size, rates[kind], 30, phase, rep)
                    record, attempts = ndr.confirmation_trial(measure)
                    observed[kind].extend(attempts)
                    if record is not None:
                        groups[kind].append(record)
            for kind, group in groups.items():
                traces = [r["relative"] for r in group]
                passing = sum(ndr.loss_pass(r["result"], .1) for r in group)
                trials[kind].append(dict(rate_pps=rates[kind],
                    records=[r["relative"] for r in observed[kind]], valid_trials=len(group),
                    passing_trials=passing, passed=successful(group)))
                if successful(group):
                    finished[kind] = {"plan": plans[kind], "frame_size": size,
                        "pdr": dict(rate_pps=rates[kind], records=traces, survey=surveys[kind],
                                    attempts=trials[kind],
                                    actual_offered_pps_median=statistics.median(
                                        r["result"]["offered_mpps"] * 1e6 for r in group))}
                elif (ndr.marginal_confirmation(group, .1) and
                      rates[kind] not in repeated_rates[kind]):
                    repeated_rates[kind].add(rates[kind])
                else:
                    source_bad = len(group) < 5
                    rates[kind] = max(1000, int(rates[kind] * (.8 if source_bad else .95)))
        if len(finished) != len(PROFILES):
            raise RuntimeError(f"Could not confirm every policy/configuration for {size} B")
        common = round(.5 * min(row["pdr"]["actual_offered_pps_median"] for row in finished.values()))
        for row in finished.values():
            row["common_load_pps"] = common
            row["common_load_records"] = []
        for rep in range(1, 6):
            rng.shuffle(order)
            for kind in order:
                plan = self.active_plan = plans[kind]
                record = self.point(plan["variant"], size, common, 30, "e2-common-load", rep)
                finished[kind]["common_load_records"].append(record["relative"])
        self.state["cases"].update({f"{kind}/{size}": row for kind, row in finished.items()})
        self.flush()

    def run_fine_sweep(self, e2_state):
        source = json.loads(e2_state.read_text())
        cases = source["cases"]
        if source["status"] != "complete" or not all(f"{kind}/128" in cases for kind in PROFILES):
            raise RuntimeError("Fine sweep requires the completed 128-byte E2 comparison")
        best = max(("adapter-dedicated", "adapter-fused"),
                   key=lambda kind: cases[f"{kind}/128"]["pdr"]["actual_offered_pps_median"])
        profiles = ("xpm-redirect", best)
        plans = {p["kind"]: p for p in self.manifest["protocol"]["plans"]}
        rates = sorted({round(1.01 * cases[f"{kind}/128"]["pdr"]["actual_offered_pps_median"])
                        for kind in profiles})
        scope = dict(profiles=profiles, frames=FINE_SIZES, fixed_rates_pps=rates,
                     e2_source=str(e2_state), source_sha256=ndr.digest(e2_state),
                     confirmation_rule="Compare 128 B with the nearest better adjacent size in the 128 B dip, if a >=0.1 pp loss difference appears, at the common offered rate with the largest such difference.")
        ndr.save(self.base / "fine-sweep-protocol.json", scope)
        selection = {}
        rng = random.Random(312128)
        order = [(kind, frame, rate) for frame in FINE_SIZES for kind in profiles for rate in rates]
        rng.shuffle(order)
        survey = {}
        for kind, frame, rate in order:
            plan = self.active_plan = plans[kind]
            record = self.point(plan["variant"], frame, rate, 5, "fine-size-survey", 1)
            if record["classification"] == "valid":
                survey[kind, frame, rate] = record["result"]["loss_pct"]
        contrast = []
        for kind in profiles:
            for rate in rates:
                center = survey.get((kind, 128, rate))
                if center is None:
                    continue
                for neighbor in (127, 129):
                    nearby = survey.get((kind, neighbor, rate))
                    if nearby is not None:
                        contrast.append((center - nearby, rate, neighbor))
        if contrast:
            gap, rate, neighbor = max(contrast)
            if gap >= .1:
                selection = dict(survey_gap_pp=gap, matched_rates_pps=[rate], frames=[128, neighbor])
                for repeat in range(1, 4):
                    chosen = [(kind, frame) for kind in profiles for frame in (128, neighbor)]
                    rng.shuffle(chosen)
                    for kind, frame in chosen:
                        plan = self.active_plan = plans[kind]
                        self.point(plan["variant"], frame, rate, 30, "fine-size-confirmation", repeat)
        ndr.save(self.base / "fine-sweep-selection.json", selection)
        self.state.update(status="complete", current=None, completed_utc=ndr.now())
        self.flush()

    def run_recheck(self, source_path):
        previous = json.loads(source_path.read_text())
        if previous["status"] != "complete":
            raise RuntimeError("Independent session requires a completed E2 campaign")
        cases = previous["cases"]
        plans = {p["kind"]: p for p in self.manifest["protocol"]["plans"]}
        pairs = []
        for size in SIZES:
            redirect = cases[f"xpm-redirect/{size}"]["pdr"]["actual_offered_pps_median"]
            best = max(("adapter-dedicated", "adapter-fused"),
                       key=lambda k: cases[f"{k}/{size}"]["pdr"]["actual_offered_pps_median"])
            adapter = cases[f"{best}/{size}"]["pdr"]["actual_offered_pps_median"]
            if size == 64:
                # Cover the first short failure, an intermediate rate, and
                # the archived higher redirect operating point.
                pairs.extend((kind, size, rate, repeats)
                             for kind in ("xpm-redirect", best)
                             for rate, repeats in ((1_810_000, 5), (3_200_000, 3), (3_617_577, 5)))
            elif abs(redirect/adapter-1) <= .10:
                pairs.extend((kind, size, round(rate), 5)
                             for kind in ("xpm-redirect", best) for rate in sorted({round(redirect), round(adapter)}))
        ndr.save(self.base / "recheck-plan.json", dict(previous=str(source_path), pairs=pairs,
                 source_sha256=ndr.digest(source_path), note="These are fixed-rate replicated comparisons. They do not repeat PDR search."))
        for kind in dict.fromkeys(kind for kind, _, _, _ in pairs):
            plan = self.active_plan = plans[kind]
            self.take_qual(plan, 64)
        randomization = random.Random(21964128)
        for rep in range(1, 6):
            order = [(kind, size, rate) for kind, size, rate, repeats in pairs if rep <= repeats]
            randomization.shuffle(order)
            for kind, size, rate in order:
                plan = self.active_plan = plans[kind]
                self.point(plan["variant"], size, rate, 30, "independent-recheck", rep)
        self.state.update(status="complete", current=None, completed_utc=ndr.now())
        self.flush()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--qualify-only", action="store_true")
    parser.add_argument("--record-git-preflight-failure", action="store_true")
    parser.add_argument("--record-slow-stop-failure", action="store_true")
    parser.add_argument("--record-runtime-exit", type=Path, metavar="KERNEL_RECORD")
    parser.add_argument("--sizes", nargs="+", type=int, choices=SIZES, default=SIZES)
    parser.add_argument("--session", type=int, default=0,
                        help="independent-session index; changes the randomized order")
    run_kind = parser.add_mutually_exclusive_group()
    run_kind.add_argument("--fine-sweep-from", type=Path)
    run_kind.add_argument("--recheck-from", type=Path)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("Existing hardware runs require root")
    if args.fine_sweep_from:
        args.sizes = FINE_SIZES
    parser_args = {"implementation_root": XPM, "generator": P4_INPUTS / "bench_capacitygen",
                   "baseline": REPO / "bench/.build/onvm_af_xdp", "paired_env": ORIGINAL, "pmd": "fixed",
                   "systems": ("xpm-o2a", "adapter-dedicated", "adapter-fused")}
    for key, value in parser_args.items():
        setattr(args, key, value)
    # The inherited user-owned checkouts are the approved benchmark source.
    checkout_safe = [REPO, XPM] + [
        args.baseline / root / repo for root in ("", "pmd/fixed") for repo in ("upstream", "upstream/dpdk")]
    child_env = {}
    for i, path in enumerate(checkout_safe):
        child_env[f"GIT_CONFIG_KEY_{i}"] = "safe.directory"
        child_env[f"GIT_CONFIG_VALUE_{i}"] = str(path)
    os.environ.update(child_env, GIT_CONFIG_COUNT=str(len(checkout_safe)))
    os.sched_setaffinity(0, {0})
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, ndr.stop)
    campaign = None
    with hardware_lock():
        try:
            if args.record_git_preflight_failure:
                state_path = args.output / "campaign-status.json"
                state = json.loads(state_path.read_text())
                current = state.get("current") or {}
                relative = current.get("directory")
                if not relative or state["status"] != "stopped":
                    raise RuntimeError("No stopped E2 attempt to record")
                failed = args.output / relative
                reason = failed.with_suffix(".log").read_text()
                if "fatal: detected dubious ownership" not in reason or (failed / "raw/state/cpu-governors.tsv").exists():
                    raise RuntimeError("Failure is not the known pre-launch Git provenance check")
                record_invalid(args.output, state, "Git ownership check before any benchmark setup")
            if args.record_slow_stop_failure:
                sys.path.insert(0, str(REPO / "bench/paper"))
                from run_point import verify_restoration
                state = json.loads((args.output / "campaign-status.json").read_text())
                if state["status"] != "stopped" or not record_slow_stop(args.output, state, verify_restoration):
                    raise RuntimeError("No stopped E2 attempt with a verified slow-shutdown record")
            if args.record_runtime_exit:
                sys.path.insert(0, str(REPO / "bench/paper"))
                from run_point import verify_restoration
                state = json.loads((args.output / "campaign-status.json").read_text())
                record_runtime_exit(args.output, state, verify_restoration, args.record_runtime_exit)
            campaign = Comparison(args)
            if args.fine_sweep_from:
                campaign.run_fine_sweep(args.fine_sweep_from)
            elif args.recheck_from:
                campaign.run_recheck(args.recheck_from)
            else:
                campaign.run()
        except Exception as error:
            if campaign is not None:
                campaign.state.update(status="stopped", error=str(error))
                campaign.flush()
            raise

if __name__ == "__main__":
    main()
