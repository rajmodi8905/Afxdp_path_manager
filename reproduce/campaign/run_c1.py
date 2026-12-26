#!/usr/bin/env python3
"""Validate the deferred-drop release on hardware using owned NF fail-stop tests."""
import argparse
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import threading
import time

from run_e1 import CAMPAIGN, HARNESS, RESULTS, write
from run_followup import Series, ndr
from nfkill_timeline import analyze_point, find_kill, parse_events, trial_timeline

BASE = RESULTS / "p5-deployment"
from paths import P4_INPUTS, hardware_lock

P4 = P4_INPUTS
OLD = BASE / "inputs"
def process_record(pid):
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return int(fields[1]), fields[19]

def target_owned(manager, binary, state):
    registered = {}
    for line in state.read_text().splitlines():
        pid, start, *_ = line.split("\t")
        registered[int(pid)] = start
    _, start = process_record(manager)
    if registered.get(manager) != start:
        raise ValueError("Manager PID is not registered to this test")
    found = []
    for pid, start in registered.items():
        try:
            parent, current = process_record(pid)
            if parent == manager and current == start and Path(f"/proc/{pid}/exe").resolve() == binary:
                found.append((pid, current))
        except OSError:
            continue
    if len(found) != 1:
        raise ValueError(f"Expected one registered child at {binary.name}, saw {len(found)}")
    return found[0]

def send_owned(directory, binary, sig, ready, stopping, errors):
    try:
        if not ready.wait(timeout=100) or stopping.is_set():
            return
        deadline = time.monotonic() + 9
        while time.monotonic() < deadline:
            if stopping.wait(timeout=0.1):
                return
        manager = int((directory / "raw/manager.pid").read_text())
        state = directory / "raw/state/pids.tsv"
        child, started = target_owned(manager, binary, state)
        pidfd = os.pidfd_open(child)
        try:
            if process_record(child) != (manager, started):
                raise ValueError("NF ownership changed before the signal")
            now = time.time_ns()
            signal.pidfd_send_signal(pidfd, sig)
        finally:
            os.close(pidfd)
        write(directory / "kill.json", dict(pid=child, manager=manager, start_ticks=started,
              monotonic_ns=time.monotonic_ns(), kill_realtime_ns=now, signal=sig.name,
              nf=binary.name, binary=str(binary)))
    except Exception as error:
        errors.append(str(error))

def recovery_audit(directory, result, variant):
    log = (directory / "raw/manager.log").read_text(errors="replace")
    records = []
    for line in log.splitlines():
        if line.startswith("{"):
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    kill = find_kill(directory)
    events = parse_events(log)
    timeline = trial_timeline(events, kill)
    stamps = timeline["events"]
    reclaim = next((r for r in events if r["event"] == "reclaim_done" and
                    r["realtime_ns"] == stamps.get("reclaim_done") and
                    r["service"] == timeline.get("service")), None)
    done = [r for r in records if r.get("frame_audit")]
    last = done[-1] if done else {}
    clean_shutdown = (all(last.get(k) == 0 for k in ("unaccounted", "overcounted", "tx_inflight"))
                      and last.get("frames", 0) > 0
                      and last.get("free", -1) + last.get("kernel_fill", -1) == last["frames"])
    has_restart = (timeline.get("killed_pid") == kill["pid"] and bool(timeline.get("new_pid")) and
                   timeline.get("new_pid") != kill["pid"] and
                   all(k in stamps for k in ("nf_exit_detected", "reclaim_start", "reclaim_done",
                                              "restart_spawned", "nf_ready", "first_packet_after_restart")) and
                   min(stamps.values()) >= kill["kill_ns"])
    reclaim_ok = bool(reclaim and reclaim.get("recovery_armed") and reclaim.get("parked")
                      and reclaim.get("quiescent") and reclaim.get("sweep_refused") == 0
                      and reclaim.get("frames_reclaimed") == sum(reclaim.get(k, -1) for k in
                          ("rx_ring_frames", "tx_ring_frames", "untagged_frames", "swept_frames")))
    changed_instances = {r.get("instance") for r in events
                         if r["realtime_ns"] in (stamps.get("reclaim_done"), stamps.get("nf_ready"))
                         and r["service"] == timeline.get("service")}
    expected = set()
    other = set()
    for error in result.get("errors", []):
        counter = re.fullmatch(r"zero-copy audit: onvm_nf (\d+) counters do not cover delivered packets", error)
        if error in {"DUT process population changed during measurement", "zero-copy audit: NF identities onvm_nf"}:
            expected.add(error)
        elif counter and int(counter[1]) in changed_instances:
            expected.add(error)
        elif (variant == "e5_throughput_o2a" and timeline.get("service") == 1 and
              error in {"payload_scan activity summary: expected 1, found 2",
                        "payload_scan drop counter unavailable"}):
            expected.add(error)
        else:
            other.add(error)
    traffic = analyze_point(directory)
    traffic.pop("summary_outage_ms", None)  # The inherited metric also counts deliberate policy drops.
    valid_measurement = bool(not other and result.get("generator_rate_pass") and traffic.get("recovered"))
    row = dict(replacement_forwarded=has_restart, frame_accounting=last, reclaim=reclaim,
               known_single_instance_harness_checks=sorted(expected), other_harness_checks=sorted(other),
               valid_receiver_measurement=valid_measurement, timeline=traffic,
               verified=bool(has_restart and clean_shutdown and reclaim_ok and valid_measurement))
    write(directory / "recovery-audit.json", row)
    return row

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pilot", action="store_true")
    args = parser.parse_args()
    if os.geteuid() != 0 or CAMPAIGN not in args.output.resolve().parents:
        parser.error("Root and a fresh campaign path are required")
    os.sched_setaffinity(0, {0})
    os.environ.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="safe.directory", GIT_CONFIG_VALUE_0=str(HARNESS))
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, ndr.stop)
    with hardware_lock():
        args.output.resolve().parent.mkdir(parents=True, exist_ok=True)
        perform(args)

def perform(args):
    output = args.output.resolve()
    run = Series(output, OLD, OLD / "paired.env",
        dict(task="C1", transmission="owned NF SIGTERM/SIGKILL", explicit_test_hook=False,
             coverage="release fail-stop with forwarding and active filtering"))
    manager = P4 / "onvm_mgr_combined"
    bpf = P4 / "af_xdp_kern.o"
    native_inputs = RESULTS / "zero-copy-manager-20261202/inputs"
    configs = {"combined_manager_onvm_only": native_inputs / "standalone.env",
               "zero_copy_ipc_o2a": OLD / "paired.env", "e5_throughput_o2a": OLD / "paired.env"}
    binaries = {"combined_manager_onvm_only": HARNESS / "examples/bridge/build/bridge",
                "zero_copy_ipc_o2a": HARNESS / "examples/simple_forward/build/simple_forward",
                "e5_throughput_o2a": HARNESS / "examples/upstream/payload_scan/build/payload_scan"}
    aes = HARNESS / "examples/upstream/aes_encrypt/build/aes_encrypt"
    run.freeze(manager, bpf, *configs.values(), *binaries.values(), aes, Path(__file__),
               HARNESS / "bench/review/nfkill_timeline.py")
    for binary in (*binaries.values(), aes):
        symbols = subprocess.check_output(["nm", "--defined-only", str(binary)], text=True)
        if not all(symbol in symbols for symbol in ("onvm_pkt_set_deferred_drop", "onvm_pkt_flush_drops")):
            raise RuntimeError(f"Deferred drop implementation missing from {binary.name}")
    opts = dict(BENCH_MANAGER_BINARY=str(manager), BENCH_BPF_OBJECT=str(bpf),
                BENCH_RX_SERIES="1", BENCH_RX_SERIES_INTERVAL_MS="10")
    variants = ("combined_manager_onvm_only", "zero_copy_ipc_o2a", "e5_throughput_o2a",
                "e5_throughput_o2a")
    signals = (signal.SIGTERM, signal.SIGKILL)
    test_plan = [(variant, signals[(block + index) % 2])
                 for block in range(5) for index, variant in enumerate(variants)]
    if args.pilot:
        test_plan = [("e5_throughput_o2a", signal.SIGTERM)]
    else:
        for rep in range(1, 4):
            run.point("e5_throughput_o2a", 64, 500_000, 30, "policy-drop-release-control", rep, opts)
    completed = []
    for repeat, (variant, signum) in enumerate(test_plan, 1):
        rate = 500_000 if variant == "e5_throughput_o2a" else 1_000_000
        label = f"terminate-{signum.name.lower()}"
        index = len(run.rows) + 1
        directory = output / f"{index:03d}-{label}-b64-{rate}-r{repeat}"
        done, ready, errors = threading.Event(), threading.Event(), []
        def watch_start():
            deadline = time.monotonic() + 95
            while not done.wait(timeout=.05):
                if (directory / "generator/start").exists():
                    ready.set()
                    return
                if time.monotonic() > deadline:
                    return
        watcher = threading.Thread(target=watch_start, daemon=True)
        injector = threading.Thread(target=send_owned, args=(directory, binaries[variant],
            signum, ready, done, errors), daemon=True)
        watcher.start()
        injector.start()
        try:
            result = run.point(variant, 64, rate, 30, label, repeat, capture_fault=True,
                               extra=opts | {"BENCH_CONFIG": str(configs[variant])})
        finally:
            done.set()
            watcher.join(timeout=2)
            injector.join(timeout=2)
            if errors:
                write(directory / "injector-errors.json", errors)
        if errors or not (directory / "kill.json").exists():
            raise RuntimeError(f"No verified fail-stop signal in {directory}")
        audit = recovery_audit(directory, result, variant)
        completed.append(dict(path=str(directory), variant=variant, signal=signum.name,
                              recovery_verified=audit["verified"]))
        write(output / "recovery-series.json", completed)
        if not audit["verified"]:
            raise RuntimeError(f"Live recovery invariant failed or was unverified in {directory}")
    write(output / "complete.json", dict(status="complete-release-failstop", count=len(completed)))

if __name__ == "__main__":
    main()
