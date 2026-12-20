#!/usr/bin/env python3
"""Fixed-rate point sequencer for the P5 deployment experiments E3 and E4.

E1/E2/E5 (A2O, 1518 B, E5 at throughput) use bench/review/ndrpdr.py's
NDR/PDR search. E3 (concurrent independent chains) and E4 (Linux TCP
coexistence) compare fixed offered loads alone vs together, which this
sequencer runs point by point through bench/paper/run_point.py, verifying host
restoration and cleaning runtime state after every point, resumably.

  sequencer.py plan   --experiment e3|e4 ...        (no privileges; prints JSON)
  sequencer.py run    --experiment e3|e4 --inputs DIR --output DIR ...   (root)

The E4 run assumes bench/p5/coexist_net.sh setup has been run (root step) and
starts iperf3 around each point that needs TCP: the server on the DUT kernel
stack (root namespace), the client in namespace xpmcoex.

E4 options: --tcp-queue --coexist-state DIR (the coexistence path was set up
with `coexist_net.sh setup --tcp-queue CPU`: TCP on its own DUT queue 1,
XPM's XSK on queue 0; verified before and after every point); the
kernel-only baseline runs the XPM generator at IDLE_PPS unless
--no-baseline-generator; --cases limits the plan to some E4 cases.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
DUT_IP, GEN_IP, NETNS, TCP_PORT = "10.77.0.1", "10.77.0.2", "xpmcoex", 5201
IDLE_PPS = 1000  # "manager attached, XPM idle" in E4 (lowest rate the runners accept cleanly)
# E4: the XPM variant and the cable that carries Linux TCP. The TCP port must
# share the DUT ingress port with the XPM traffic, and the generator port of
# that cable must be transmit-only (it runs with --promiscuous rx).
COEXIST = {
    "zero_copy_ipc_o2a": "dpdk",     # XPM enters DUT_DPDK; TCP on GEN_DPDK <-> DUT_DPDK
    "zero_copy_ipc_a2o": "af_xdp",   # XPM enters DUT_AF_XDP; TCP on GEN_AF_XDP <-> DUT_AF_XDP
}


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def line_rate(frame_size):
    return math.floor(1e11 / ((frame_size + 20) * 8))


# --------------------------------------------------------------------------
# Plans (pure; unit-tested; also the run counts in the campaign plan).

def plan_e3(sizes, native_pdr, onvm_pdr, fractions=(0.5, 0.9), repetitions=5):
    """Each size x load: native alone, ONVM alone, both; same per-chain rates.

    native_pdr/onvm_pdr map frame size -> confirmed single-chain PDR pps.
    Alone and together runs of one (size, load, repetition) are adjacent so
    slow drift affects them alike; the order rotates with the repetition.
    """
    points = []
    orders = (("native", "onvm", "both"), ("onvm", "both", "native"), ("both", "native", "onvm"))
    for size in sizes:
        for fraction in fractions:
            native = max(1000, round(native_pdr[size] * fraction))
            onvm = max(1000, round(onvm_pdr[size] * fraction))
            for rep in range(1, repetitions + 1):
                for active in orders[(rep - 1) % 3]:
                    points.append(dict(experiment="e3", variant="independent_concurrent",
                                       frame_size=size, load_fraction=fraction, active=active,
                                       native_pps=native, onvm_pps=onvm, repetition=rep, tcp=False))
    return points


E4_CASES = ("tcp_kernel_only", "tcp_xpm_idle", "xpm_alone", "xpm_and_tcp")


def plan_e4(variant, sizes, pdr, fractions=(0.5, 0.9), repetitions=5,
            baseline_generator_pps=None, cases=None):
    """Per size x load: XPM alone, XPM + TCP; plus TCP with XPM idle.

    tcp_kernel_only (no manager, no XDP program) is one baseline per
    repetition, independent of size. With baseline_generator_pps the baseline
    also runs the XPM generator at that rate and the first frame size, so all
    TCP conditions share the generator-port state. cases keeps only those
    E4 cases (e.g. the no-load TCP check: tcp_kernel_only tcp_xpm_idle).
    """
    if variant not in COEXIST:
        raise ValueError(f"E4 supports {sorted(COEXIST)}")
    if cases is not None and not set(cases) <= set(E4_CASES):
        raise ValueError(f"E4 cases are {E4_CASES}")
    points = []
    for rep in range(1, repetitions + 1):
        baseline = dict(experiment="e4", variant=None, case="tcp_kernel_only", frame_size=None,
                        load_fraction=0.0, rate_pps=0, repetition=rep, tcp=True)
        if baseline_generator_pps:
            baseline.update(generator_variant=variant, generator_pps=baseline_generator_pps,
                            generator_frame_size=sizes[0])
        points.append(baseline)
        for size in sizes:
            points.append(dict(experiment="e4", variant=variant, case="tcp_xpm_idle", frame_size=size,
                               load_fraction=0.0, rate_pps=IDLE_PPS, repetition=rep, tcp=True))
            for fraction in fractions:
                rate = max(1000, round(pdr[size] * fraction))
                for case, tcp in (("xpm_alone", False), ("xpm_and_tcp", True)) if rep % 2 else \
                                 (("xpm_and_tcp", True), ("xpm_alone", False)):
                    points.append(dict(experiment="e4", variant=variant, case=case, frame_size=size,
                                       load_fraction=fraction, rate_pps=rate, repetition=rep, tcp=tcp))
    if cases is not None:
        points = [p for p in points if p["case"] in cases]
    return points


def identity(point):
    return json.dumps({k: point[k] for k in sorted(point)}, sort_keys=True)


def point_directory(point, index):
    if point["experiment"] == "e3":
        name = f"{point['frame_size']}/{index:04d}-{point['active']}-{point['load_fraction']}-r{point['repetition']}"
    else:
        name = f"{point['frame_size'] or 'kernel'}/{index:04d}-{point['case']}-{point['load_fraction']}-r{point['repetition']}"
    return Path("points") / point["experiment"] / name


# --------------------------------------------------------------------------
# iperf3 goodput inside the generator's measured window (pure; unit-tested).

def iperf_window_goodput(server_json, launch_wall, window_start, window_end, margin=0.0):
    """Receiver goodput over iperf3 intervals lying wholly in the window.

    launch_wall is the wall-clock time the server test started (recorded by the
    sequencer when the server accepted; falls back to the JSON's 1-s
    timesecs). Intervals are [launch + start, launch + end] seconds.
    """
    intervals = server_json.get("intervals", [])
    selected, total_bytes, total_seconds = [], 0, 0.0
    for interval in intervals:
        s = interval["sum"]
        start, end = launch_wall + s["start"], launch_wall + s["end"]
        if start >= window_start + margin and end <= window_end - margin and s["seconds"] > 0:
            selected.append((s["start"], s["end"]))
            total_bytes += s["bytes"]
            total_seconds += s["seconds"]
    return {"intervals_used": len(selected), "seconds": total_seconds, "bytes": total_bytes,
            "goodput_gbps": total_bytes * 8 / total_seconds / 1e9 if total_seconds else None,
            "first_interval": selected[0] if selected else None,
            "last_interval": selected[-1] if selected else None}


def iperf_window_sender(client_json, launch_wall, window_start, window_end, margin=0.0):
    """Sender-side retransmits and goodput over client intervals in the window.

    Same interval selection as iperf_window_goodput. The whole-run
    end.sum_sent.retransmits also counts the XDP attach/detach and generator
    start/stop transients outside the measured window, so it is reported
    separately (whole_run_retransmits), never as the condition's figure.
    """
    used, retransmits, total_bytes, total_seconds, missing = 0, 0, 0, 0.0, False
    for interval in client_json.get("intervals", []):
        s = interval["sum"]
        start, end = launch_wall + s["start"], launch_wall + s["end"]
        if start >= window_start + margin and end <= window_end - margin and s["seconds"] > 0:
            used += 1
            total_bytes += s["bytes"]
            total_seconds += s["seconds"]
            if s.get("retransmits") is None:
                missing = True
            else:
                retransmits += s["retransmits"]
    return {"intervals_used": used, "retransmits": None if missing or not used else retransmits,
            "retransmits_per_s": retransmits / total_seconds if total_seconds and not missing else None,
            "sender_goodput_gbps": total_bytes * 8 / total_seconds / 1e9 if total_seconds else None,
            "whole_run_retransmits": client_json.get("end", {}).get("sum_sent", {}).get("retransmits")}


def tcp_record(server_json, client_json, launch_wall, window_start, window_end, margin=1.0):
    """The record["tcp"] entry: window-scoped receiver goodput and retransmits."""
    tcp = iperf_window_goodput(server_json, launch_wall, window_start, window_end, margin)
    sender = iperf_window_sender(client_json, launch_wall, window_start, window_end, margin)
    tcp.update(retransmits=sender["retransmits"], retransmits_scope="measured_window",
               retransmits_per_s=sender["retransmits_per_s"],
               retransmit_intervals_used=sender["intervals_used"],
               sender_goodput_gbps=sender["sender_goodput_gbps"],
               retransmits_whole_run=sender["whole_run_retransmits"])
    return tcp


def profile_value(path, key):
    """KEY=VALUE from a shell profile such as the frozen paired.env."""
    for line in Path(path).read_text().splitlines():
        name, sep, value = line.strip().partition("=")
        if sep and name == key:
            return value.strip().strip('"')
    raise KeyError(f"{key} missing from {path}")


def cpu_set(text):
    cpus = set()
    for part in text.split(","):
        if part:
            lo, _, hi = part.partition("-")
            cpus.update(range(int(lo), int(hi or lo) + 1))
    return cpus


def channel_overrides(tcp_queue_state):
    """BENCH_CHANNEL_OVERRIDES for bench/common/nic.sh from tcp-queue.json."""
    if not tcp_queue_state:
        return None
    return f"{tcp_queue_state['iface']}={tcp_queue_state['queue'] + 1}"


def measured_window(point_dir):
    """Wall-clock generator measurement window from its control files."""
    generators = sorted(Path(point_dir).glob("generator*"))
    starts, ends = [], []
    for directory in generators:
        start, complete = directory / "start", directory / "measurement-complete"
        if start.exists() and complete.exists():
            starts.append(start.stat().st_mtime)
            ends.append(complete.stat().st_mtime)
    if not starts:
        return None
    return max(starts), min(ends)


# --------------------------------------------------------------------------
# Hardware run (root).

class Sequencer:
    def __init__(self, args):
        self.args = args
        self.root = args.harness_root.resolve()
        self.base = args.output.resolve()
        if (self.root / "bench/results").resolve() not in self.base.parents:
            raise ValueError("output must be under harness bench/results")
        self.base.mkdir(parents=True, exist_ok=True)
        self.state_path = self.base / "sequencer-status.json"
        self.state = json.loads(self.state_path.read_text()) if self.state_path.exists() else \
            {"started_utc": now(), "points": [], "status": "preparing"}
        self.inputs = args.inputs.resolve()
        manifest = json.loads((self.inputs / "inputs-manifest.json").read_text())
        for name, expected in manifest["sha256"].items():
            if digest(self.inputs / name) != expected:
                raise RuntimeError(f"frozen input changed: {name}")
        self.manifest = manifest
        self.tcp_queue = None
        if args.experiment == "e4":
            dut_cpus = cpu_set(profile_value(self.inputs / "paired.env", "DUT_BENCH_CPUS"))
            self.iperf_server_measured = args.iperf_server_cpu in dut_cpus
            if not self.iperf_server_measured and not args.allow_unmeasured_iperf_cpu:
                raise RuntimeError(f"--iperf-server-cpu {args.iperf_server_cpu} lies outside DUT_BENCH_CPUS; "
                                   "its TCP work would be unaccounted (--allow-unmeasured-iperf-cpu to insist)")
        if args.experiment == "e4" and args.tcp_queue:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import tcp_queue
            self.tcp_queue_module = tcp_queue
            self.tcp_queue = tcp_queue.verify(args.coexist_state.resolve())
            if self.tcp_queue["cpu"] != args.iperf_server_cpu:
                raise RuntimeError(f"TCP queue IRQ CPU {self.tcp_queue['cpu']} != --iperf-server-cpu "
                                   f"{args.iperf_server_cpu}; keep the softirq and the server together")
        settings = self.settings()
        if self.state.setdefault("settings", settings) != settings:
            raise RuntimeError("campaign settings differ from the recorded ones; use a new --output: "
                               f"{self.state['settings']} vs {settings}")

    def settings(self):
        if self.args.experiment != "e4":
            return {}
        queue = self.tcp_queue
        return {"tcp_queue": None if queue is None else {k: queue[k] for k in ("iface", "queue", "cpu", "loc")},
                "iperf_server_cpu": self.args.iperf_server_cpu, "iperf_client_cpu": self.args.iperf_client_cpu,
                "iperf_server_cpu_in_dut_set": self.iperf_server_measured,
                "baseline_generator_pps": None if self.args.no_baseline_generator else IDLE_PPS}

    def check_tcp_queue(self, before_point):
        """Before a point: IRQ back on its CPU, then everything verified (fatal).

        After a point: channels, rule, n-tuple and RSS must be intact (fatal);
        the IRQ may have been moved by irqbalance, which runs between points
        (capacity_support pauses it during each measured point).
        """
        if self.tcp_queue is None:
            return None
        state_dir = self.args.coexist_state.resolve()
        if before_point:
            previous = self.tcp_queue_module.reassert_irq(state_dir)
            self.tcp_queue_module.verify(state_dir)
            return {"irq_affinity_found": previous}
        self.tcp_queue_module.verify(state_dir, check_irq=False)
        return {"verified_after_point": True}

    def flush(self):
        self.state["updated_utc"] = now()
        pending = self.state_path.with_suffix(".pending")
        pending.write_text(json.dumps(self.state, indent=2, sort_keys=True) + "\n")
        pending.replace(self.state_path)

    def environment(self, point):
        env = {k: v for k, v in os.environ.items() if not k.startswith("BENCH_")}
        env.update({
            "BENCH_CAPACITY_MODE": "1", "BENCH_NATIVE_NFS": "2", "BENCH_ONVM_NFS": "2",
            "BENCH_IMPLEMENTATION_ROOT": self.manifest["implementation_root"],
            "BENCH_MANAGER_BINARY": str(self.inputs / "onvm_mgr_combined"),
            "BENCH_BPF_OBJECT": str(self.inputs / "af_xdp_kern.o"),
            "BENCH_CAPACITY_GENERATOR": str(self.inputs / "bench_capacitygen"),
            "BENCH_CONFIG": str(self.inputs / "paired.env"),
            "BENCH_PAIRED_IRQ_CPU": "23", "BENCH_FLASH_SINGLE_QUEUE_IRQ_CPU": "31",
        })
        if point["experiment"] == "e3":
            env.update(BENCH_CONCURRENT_ACTIVE=point["active"],
                       BENCH_CONCURRENT_ONVM_PPS=str(point["onvm_pps"]))
            if self.args.split_irq:
                # One queue-IRQ core per DUT port (each chain alone already had
                # core 23 to itself); requires a profile with DUT_BENCH_CPUS=22-31.
                env.update(BENCH_DUT_AF_XDP_IRQ_CPU="23", BENCH_DUT_DPDK_IRQ_CPU="22",
                           BENCH_E3_ONVM_TX_CPU="14")
        else:
            env["BENCH_REQUIRE_ZERO_COPY_AUDIT"] = "1"
            # Pass rule installed in every E4 manager run, TCP or not, so the
            # only difference between xpm_alone and xpm_and_tcp is the TCP load.
            env["BENCH_XDP_PASS"] = f"tcp:{TCP_PORT}"
            env["BENCH_GEN_PROMISCUOUS"] = "rx"
            if self.tcp_queue is not None:
                # nic.sh prepare would otherwise cut the TCP queue's port back
                # to BENCH_QUEUE_COUNT channels at every point.
                env["BENCH_CHANNEL_OVERRIDES"] = channel_overrides(self.tcp_queue)
        return env

    def start_iperf(self, directory, seconds):
        server_cpu, client_cpu = str(self.args.iperf_server_cpu), str(self.args.iperf_client_cpu)
        server = subprocess.Popen(["taskset", "-c", server_cpu, "iperf3", "-s", "-1", "-B", DUT_IP,
                                   "-p", str(TCP_PORT), "-J", "--logfile", str(directory / "iperf-server.json")])
        time.sleep(0.5)
        launch = time.time()
        client = subprocess.Popen(["ip", "netns", "exec", NETNS, "taskset", "-c", client_cpu, "iperf3",
                                   "-c", DUT_IP, "-B", GEN_IP, "-p", str(TCP_PORT), "-t", str(seconds),
                                   "-i", "1", "-J", "--logfile", str(directory / "iperf-client.json")])
        return server, client, launch

    def start_baseline_generator(self, point, directory, seconds):
        """Kernel-only baseline: capacitygen at IDLE_PPS, nothing on the DUT."""
        log = directory.with_suffix(".log").open("w")
        process = subprocess.Popen([sys.executable, str(self.root / "bench/p5/baseline_generator.py"),
                                    "--output", str(directory), "--variant", point["generator_variant"],
                                    "--frame-size", str(point["generator_frame_size"]),
                                    "--rate-pps", str(point["generator_pps"]), "--duration", str(seconds)],
                                   env=self.environment(point), stdout=log, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 120
        while not (directory / "generator/start").exists():
            if process.poll() is not None or time.monotonic() > deadline:
                break
            time.sleep(0.1)
        return process

    @staticmethod
    def stop_iperf(server, client):
        for process in (client, server):
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
        for process in (client, server):
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=10)

    def run_point(self, point, directory):
        sys.path.insert(0, str(self.root / "bench/paper"))
        sys.path.insert(0, str(self.root / "bench/review"))
        from run_point import verify_restoration
        from runtime_cleanup import clean_point, ensure_capacity
        ensure_capacity()
        rate = point["native_pps"] if point["experiment"] == "e3" else point["rate_pps"]
        directory.parent.mkdir(parents=True, exist_ok=True)
        with directory.with_suffix(".log").open("w") as log:
            completed = subprocess.run([
                sys.executable, str(self.root / "bench/paper/run_point.py"),
                "--variant", point["variant"], "--frame-size", str(point["frame_size"]),
                "--offered-pps", str(rate), "--duration", str(self.args.duration),
                "--repetition", str(point["repetition"]),
                "--load-label", f"{point['experiment']}-{point.get('case', point.get('active'))}",
                "--output", str(directory)], env=self.environment(point), stdout=log, stderr=subprocess.STDOUT)
        verify_restoration(directory, point["variant"])
        cleanup = clean_point(directory, self.root / "bench/results")
        (directory / "raw/runtime-cleanup.json").write_text(json.dumps(cleanup, indent=2) + "\n")
        if any(entry["status"] not in ("removed", "absent") for entry in cleanup):
            raise RuntimeError("runtime state still active after point: " + str(directory))
        return completed.returncode

    def run(self):
        points = plan(self.args)
        done = {entry["identity"] for entry in self.state["points"]}
        self.state.update(status="running", planned=len(points))
        self.flush()
        for index, point in enumerate(points, 1):
            key = identity(point)
            if key in done:
                continue
            directory = self.base / point_directory(point, index)
            if directory.exists():
                raise RuntimeError("unrecorded attempted point exists; inspect it: " + str(directory))
            directory.mkdir(parents=True)
            record = dict(identity=key, point=point, relative=str(directory.relative_to(self.base)),
                          started_utc=now())
            print(now(), "START", record["relative"], flush=True)
            iperf = generator = None
            queue_check = self.check_tcp_queue(before_point=True)
            if queue_check:
                record["tcp_queue_before"] = queue_check
            try:
                if point["variant"] is None and point.get("generator_pps"):
                    # Outlasts the iperf test below (duration + 4 s) with margin.
                    generator = self.start_baseline_generator(point, directory, self.args.duration + 12)
                    if not (directory / "generator/start").exists():
                        raise RuntimeError("baseline generator did not start; see " +
                                           str(directory.with_suffix(".log")))
                if point["tcp"]:
                    if point["variant"] is None:
                        seconds = self.args.duration + 4
                    else:
                        # Covers manager start, MAC learning, warmup and the
                        # measured interval; only intervals inside it count.
                        seconds = self.args.duration + self.args.tcp_lead_seconds
                    iperf = self.start_iperf(directory, seconds)
                    record["iperf_launch_wall"] = iperf[2]
                if point["variant"] is None:
                    window_start = time.time() + 1.5
                    time.sleep(self.args.duration + 3)
                    window_end = window_start + self.args.duration
                    record["returncode"] = 0
                else:
                    record["returncode"] = self.run_point(point, directory)
                    window = measured_window(directory)
                    window_start, window_end = window if window else (None, None)
            finally:
                if iperf:
                    self.stop_iperf(iperf[0], iperf[1])
                if generator is not None:
                    try:
                        status = generator.wait(timeout=self.args.duration + 120)
                    except subprocess.TimeoutExpired:
                        generator.send_signal(signal.SIGINT)
                        status = generator.wait(timeout=60)
                    record["baseline_generator_returncode"] = status
                    if status == 1:
                        # baseline_generator.py could not restore the host.
                        self.state["points"].append(dict(record, finished_utc=now()))
                        self.state.update(status="failed-host-restore")
                        self.flush()
                        raise RuntimeError("baseline generator host restoration failed: " + str(directory))
            queue_check = self.check_tcp_queue(before_point=False)
            if queue_check:
                record["tcp_queue_after"] = queue_check
            record["measured_window_wall"] = [window_start, window_end]
            if iperf and window_start:
                try:
                    server = json.loads((directory / "iperf-server.json").read_text())
                    client = json.loads((directory / "iperf-client.json").read_text())
                    record["tcp"] = tcp_record(server, client, record["iperf_launch_wall"],
                                               window_start, window_end, margin=1.0)
                except (OSError, json.JSONDecodeError, KeyError) as error:
                    record["tcp_error"] = f"iperf3 output unusable: {error}"
            if record.get("baseline_generator_returncode"):
                record["tcp_error"] = "baseline generator failed (host restored); TCP figure not comparable"
            summary = directory / "point.json"
            record["point_json"] = summary.exists()
            record["finished_utc"] = now()
            self.state["points"].append(record)
            self.flush()
            print(now(), "DONE", record["relative"], "rc", record["returncode"], flush=True)
        self.state.update(status="complete", completed_utc=now())
        self.flush()


def prepare_inputs(implementation, generator, profile, destination):
    """Freeze the binaries and profile a run uses (no privileges needed)."""
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=False)
    files = {
        "onvm_mgr_combined": Path(implementation) / "onvm/onvm_mgr/build/onvm_mgr_combined",
        "af_xdp_kern.o": Path(implementation) / "onvm/onvm_mgr/afxdp/af_xdp_kern.o",
        "bench_capacitygen": Path(generator),
        "paired.env": Path(profile),
    }
    for name, source in files.items():
        shutil.copy2(source, destination / name)
    manifest = {"created_utc": now(), "implementation_root": str(Path(implementation).resolve()),
                "implementation_git_sha": subprocess.check_output(
                    ["git", "-C", str(implementation), "rev-parse", "HEAD"], text=True).strip(),
                "sources": {k: str(v) for k, v in files.items()},
                "sha256": {name: digest(destination / name) for name in files}}
    (destination / "inputs-manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return manifest


def plan(args):
    if args.experiment == "e3":
        return plan_e3(args.sizes, args.native_pdr, args.onvm_pdr, args.fractions, args.repetitions)
    return plan_e4(args.variant, args.sizes, args.pdr, args.fractions, args.repetitions,
                   baseline_generator_pps=None if args.no_baseline_generator else IDLE_PPS,
                   cases=args.cases)


def size_rates(text):
    """'64=3000000,1518=800000' -> {64: 3000000, 1518: 800000}."""
    result = {}
    for item in text.split(","):
        size, _, rate = item.partition("=")
        result[int(size)] = int(rate)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("plan", "prepare-inputs", "run"))
    parser.add_argument("--experiment", choices=("e3", "e4"))
    parser.add_argument("--variant", choices=sorted(COEXIST), default="zero_copy_ipc_o2a")
    parser.add_argument("--sizes", nargs="+", type=int, default=[64, 1518])
    parser.add_argument("--fractions", nargs="+", type=float, default=[0.5, 0.9])
    parser.add_argument("--repetitions", type=int, default=5)
    parser.add_argument("--duration", type=int, default=30)
    parser.add_argument("--native-pdr", type=size_rates, help="E3: SIZE=PPS,... confirmed native-only PDR")
    parser.add_argument("--onvm-pdr", type=size_rates, help="E3: SIZE=PPS,... confirmed ONVM-only PDR")
    parser.add_argument("--pdr", type=size_rates, help="E4: SIZE=PPS,... confirmed PDR of --variant")
    parser.add_argument("--split-irq", action="store_true",
                        help="E3: separate queue-IRQ cores for the two DUT ports (needs DUT_BENCH_CPUS=22-31)")
    parser.add_argument("--tcp-lead-seconds", type=int, default=120)
    # CPU 23 is the one DUT CPU (DUT_BENCH_CPUS=23-31) without a busy-wait
    # thread in the O2A core plan: it holds only the manager's stats/control
    # thread (afxdp_mgr_thread_main, usleep(10 ms) loop) and the queue-0 IRQs
    # (BENCH_PAIRED_IRQ_CPU=23); 24-31 run busy-wait RX/TX/NF threads (an
    # iperf3 server there gets at most a CFS share against a poller), the
    # generator owns 1-22 (15 is its only unused lcore and hosts the client),
    # and CPU 0 is the housekeeping CPU outside the measured set, where host
    # isolation confines every system service and where TCP's CPU cost would
    # be invisible to the DUT accounting. On 23 the iperf3 server and (with
    # --tcp-queue) the queue-1 softirq are inside the measured DUT set, next
    # to the queue-0 NAPI they compete with: that contention is the
    # coexistence cost and is counted, not hidden.
    parser.add_argument("--iperf-server-cpu", type=int, default=23,
                        help="DUT-side iperf3 server CPU (default 23: in DUT_BENCH_CPUS, no busy-wait thread)")
    parser.add_argument("--allow-unmeasured-iperf-cpu", action="store_true",
                        help="E4: accept an iperf3 server CPU outside DUT_BENCH_CPUS (recorded in settings)")
    parser.add_argument("--iperf-client-cpu", type=int, default=15,
                        help="generator-side iperf3 (an unused generator CPU)")
    parser.add_argument("--tcp-queue", action="store_true",
                        help="E4: TCP has its own DUT queue (coexist_net.sh setup --tcp-queue CPU)")
    parser.add_argument("--coexist-state", type=Path,
                        help="E4: the coexist_net.sh --state DIR (needed with --tcp-queue)")
    parser.add_argument("--no-baseline-generator", action="store_true",
                        help="E4: historical kernel-only baseline without the generator")
    parser.add_argument("--cases", nargs="+", choices=E4_CASES,
                        help="E4: run only these cases (e.g. tcp_kernel_only tcp_xpm_idle)")
    parser.add_argument("--harness-root", type=Path, default=ROOT)
    parser.add_argument("--inputs", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--implementation-root", type=Path)
    parser.add_argument("--generator-binary", type=Path)
    parser.add_argument("--profile", type=Path)
    args = parser.parse_args()
    if args.command == "prepare-inputs":
        if not (args.implementation_root and args.generator_binary and args.profile and args.inputs):
            parser.error("prepare-inputs needs --implementation-root --generator-binary --profile --inputs")
        print(json.dumps(prepare_inputs(args.implementation_root, args.generator_binary,
                                        args.profile, args.inputs), indent=2))
        return 0
    if args.experiment == "e3" and not (args.native_pdr and args.onvm_pdr):
        parser.error("e3 needs --native-pdr and --onvm-pdr")
    if args.experiment == "e4" and not args.pdr:
        parser.error("e4 needs --pdr")
    if args.experiment is None:
        parser.error("--experiment required")
    if args.tcp_queue and not args.coexist_state:
        parser.error("--tcp-queue needs --coexist-state")
    if args.command == "plan":
        points = plan(args)
        print(json.dumps({"points": len(points), "plan": points}, indent=2))
        return 0
    if os.geteuid() != 0:
        parser.error("run is a root step")
    if not (args.inputs and args.output):
        parser.error("run needs --inputs and --output")
    os.sched_setaffinity(0, {0})
    with (args.harness_root / "bench/results/.paper-hardware.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        Sequencer(args).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
