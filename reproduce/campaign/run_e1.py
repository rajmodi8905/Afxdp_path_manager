#!/usr/bin/env python3
"""Run exact E1 conditions with frozen P5 binaries and reversible bench setup."""
from datetime import datetime, timezone
import argparse
import hashlib
import json
import os
from pathlib import Path
import random
import resource
import re
import signal
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paths import CAMPAIGN, HARNESS, RESULTS, hardware_lock
INPUTS = RESULTS / "p5-deployment/inputs"
for relative in ("bench/p5", "bench/review", "bench/paper", "bench/common", "bench/capacity"):
    sys.path.insert(0, str(HARNESS / relative))
from baseline_generator import generator_argv
from capacity_support import prepare, restore, verify_no_pause
from measure_point import generator_mode_arguments
from metadata import parse_env
from runtime_cleanup import clean_point, ensure_capacity
from run_point import verify_restoration
import tcp_queue

DUT_IP = "10.77.0.1"
GEN_IP = "10.77.0.2"
VARIANT = "zero_copy_ipc_o2a"
CONDITIONS = {label: (label in "CDEFG", label in "EFG", queue)
              for label, queue in zip("ABCDEFG", (0, 1, 0, 1, 0, 1, None))}
RATE = 3_285_000
MATCH_TOLERANCE = 0.005
QUEUE_CPU = 23
TCP_CLIENT_CPU = 15

def read(path):
    return json.loads(path.read_text())

def write(path, value):
    tmp = path.with_suffix(".pending")
    tmp.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
    tmp.replace(path)

def run(*argv, env=None):
    return subprocess.check_output(argv, text=True, env=env, stderr=subprocess.STDOUT)

def snapshot(directory, label, iface, pci):
    at = time.time()
    link = run("ethtool", "-S", iface)
    coarsest = {"wall_start": at, "wall_end": time.time(),
                "queues": {k: int(v) for k, v in re.findall(r"^\s*(\w+):\s*(\d+)\s*$", link, re.M)},
                "channels": run("ethtool", "-l", iface), "rule": run("ethtool", "-n", iface),
                "xdp": run("bpftool", "net", "show", "dev", iface)}
    for name in ("stat", "interrupts", "softirqs"):
        (directory / f"{label}-{name}.txt").write_text(Path("/proc", name).read_text())
    coarsest["irq"] = {}
    interrupts = (directory / f"{label}-interrupts.txt").read_text()
    for q in range(2):
        irq = tcp_queue.comp_irq(interrupts, pci, q)
        if irq is not None:
            coarsest["irq"][str(q)] = {"irq": irq, "affinity": Path(
                f"/proc/irq/{irq}/effective_affinity_list").read_text().strip()}
    write(directory / f"{label}.json", coarsest)
    return coarsest

def pause_until(condition, seconds, active=()):
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end or any(p.poll() is not None for p in active):
            raise RuntimeError("Process exited or synchronization deadline expired")
        time.sleep(0.02)

def start(directory, name, command, env=None):
    with (directory / f"{name}.log").open("w") as stream:
        return subprocess.Popen(command, stdout=stream, stderr=subprocess.STDOUT, env=env, cwd=HARNESS)

def stop(process):
    if process is None:
        return
    if process.poll() is None:
        process.send_signal(signal.SIGINT)
        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(timeout=10)
    return process.returncode

def start_tcp(directory):
    server = start(directory, "tcp-server-ctrl", ["taskset", "-c", str(QUEUE_CPU), "iperf3",
        "-s", "-1", "-B", DUT_IP, "-p", "5201", "-J", "--logfile", str(directory / "iperf-server.json")])
    try:
        pause_until(lambda: ":5201" in run("ss", "-lntH", "sport", "=", ":5201"), 5, (server,))
        client = start(directory, "tcp-client-ctrl", ["ip", "netns", "exec", "xpmcoex",
            "taskset", "-c", str(TCP_CLIENT_CPU), "iperf3", "-c", DUT_IP, "-B", GEN_IP,
            "-p", "5201", "-P", "1", "-t", "140", "-i", "0.1", "-J",
            "--logfile", str(directory / "iperf-client.json")])
    except Exception:
        stop(server)
        raise
    return server, client

def tcp_socket(directory, tag):
    before = time.time()
    listing = run("ss", "-tinH", "state", "established", "( sport = :5201 )")
    midpoint = (before + time.time()) / 2
    (directory / f"ss-{tag}.txt").write_text(listing)
    entries = {}
    for match in re.finditer(r"(?m)^[^\n]*10\.77\.0\.1:5201\s+(10\.77\.0\.2:\d+)[^\n]*\n[^\n]*", listing):
        bytes_received = re.search(r"\bbytes_received:(\d+)", match.group(0))
        if bytes_received:
            entries[match.group(1)] = int(bytes_received[1])
    sender_listing = run("ip", "netns", "exec", "xpmcoex", "ss", "-tinH", "state", "established", "( dport = :5201 )")
    (directory / f"ss-sender-{tag}.txt").write_text(sender_listing)
    retransmits = {}
    for match in re.finditer(r"(?m)^[^\n]*(10\.77\.0\.2:\d+)\s+10\.77\.0\.1:5201[^\n]*\n[^\n]*", sender_listing):
        retrans = re.search(r"\bretrans:\d+/(\d+)", match.group(0))
        retransmits[match.group(1)] = int(retrans[1]) if retrans else 0
    return {"wall": midpoint, "bytes_received": entries, "sender_retransmits": retransmits}

def wait_tcp(directory, tcp, warmup):
    pause_until(lambda: max(tcp_socket(directory, "startup")["bytes_received"].values(), default=0)
                >= 65536, 12, tcp)
    time.sleep(warmup)
    if any(p.poll() is not None for p in tcp):
        raise RuntimeError("TCP process exited before XPM measurement")

def socket_rate(before, after):
    same = before["bytes_received"].keys() & after["bytes_received"].keys()
    if not same:
        raise ValueError("No stable TCP receiver socket across measurement")
    endpoint = max(same, key=before["bytes_received"].get)
    length = after["wall"] - before["wall"]
    received = after["bytes_received"][endpoint] - before["bytes_received"][endpoint]
    if length <= 0 or received < 0:
        raise ValueError("Invalid TCP byte-counter sample")
    start_retrans = before["sender_retransmits"].get(endpoint)
    end_retrans = after["sender_retransmits"].get(endpoint)
    retransmits = end_retrans - start_retrans if start_retrans is not None and end_retrans is not None else None
    if retransmits is not None and retransmits < 0:
        retransmits = None
    return {"receiver_mbps": received * 8 / length / 1e6, "receiver_bytes": received,
            "receiver_seconds": length, "peer": endpoint, "sender_retransmits": retransmits,
            "sender_retransmits_scope": "Linux sender TCP_INFO same data socket around receiver window"}

def enable_queue(net, queue):
    state = read(net / "tcp-queue.json")
    iface = state["iface"]
    listing = run("ethtool", "-n", iface)
    old = tcp_queue.rule_block(listing, state["loc"])
    if old is None or not any(tcp_queue.rule_matches(listing, state["loc"], state["port"], q,
                                                   state["dst_ip"]) for q in (0, 1)):
        raise RuntimeError("Owned TCP steering rule disappeared or changed")
    if not tcp_queue.rule_matches(listing, state["loc"], state["port"], queue, state["dst_ip"]):
        run("ethtool", "-N", iface, "delete", str(state["loc"]))
        run(*tcp_queue.rule_argv(iface, state["port"], state["dst_ip"], queue, state["loc"]))
    tcp_queue.reassert_irq(net)
    observed = tcp_queue.observe(iface, state["pci"], state["loc"], state["port"], state["dst_ip"], queue)
    if observed["channels"] != 2 or set(observed["indirection"]) != {0} or not observed["rule_matches"]:
        raise RuntimeError(f"Unexpected queue setup: {observed}")

def env_for(config):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("BENCH_", "AFXDP_"))}
    env.update(BENCH_CAPACITY_MODE="1", BENCH_NATIVE_NFS="2", BENCH_ONVM_NFS="2",
        BENCH_IMPLEMENTATION_ROOT=str(HARNESS), BENCH_MANAGER_BINARY=str(INPUTS / "onvm_mgr_combined"),
        BENCH_BPF_OBJECT=str(INPUTS / "af_xdp_kern.o"), BENCH_CAPACITY_GENERATOR=str(INPUTS / "bench_capacitygen"),
        BENCH_CONFIG=str(INPUTS / "paired.env"), BENCH_PAIRED_IRQ_CPU="23",
        BENCH_CHANNEL_OVERRIDES=f"{config['DUT_DPDK']}=2", BENCH_XDP_PASS="tcp:5201",
        BENCH_REQUIRE_ZERO_COPY_AUDIT="1", BENCH_GEN_PROMISCUOUS="rx", BENCH_ISOLATE_IRQS="0",
        BENCH_POINT_WARMUP_SECONDS="5", PYTHONDONTWRITEBYTECODE="1")
    return env

def gate_memory():
    mem = Path("/proc/meminfo").read_text()
    available = int(re.search(r"^MemAvailable:\s+(\d+)", mem, re.M)[1])
    if available < 16 * 1024 * 1024:
        raise RuntimeError("Less than 16 GiB available ahead of the existing 2+4 GiB hugepage budget")
    ensure_capacity()

def state_command(name, action, state, env):
    return run("bash", str(HARNESS / "bench/common" / f"{name}.sh"), action, str(state), env=env)

def idle_manager(directory, config, env, duration):
    raw = directory / "raw"
    huge_dir = raw / "state/hugetlbfs"
    prefix = f"bench_e1_idle_{directory.parent.name}_{directory.name}"
    menv = env | dict(AFXDP_CROSSCHAIN_MODE="o2a", AFXDP_O2A_AFTER_SERVICE="2",
        AFXDP_O2A_TARGET_NATIVE="0", AFXDP_XDP_PASS="tcp:5201", AFXDP_CROSSING_COPY="0",
        AFXDP_NEED_WAKEUP="0", AFXDP_MANAGER_CORE="23", AFXDP_NATIVE_NF_CORES="26,27",
        AFXDP_ONVM_NF_CORES="30,31", AFXDP_HUGE_DIR=str(huge_dir),
        AFXDP_FILE_PREFIX=prefix, AFXDP_CHILD_LOG_DIR=str(raw))
    command = ["taskset", "-c", config["DUT_BENCH_CPUS"], "stdbuf", "-oL", "-eL",
        str(INPUTS / "onvm_mgr_combined"), "-l", config["DUT_BENCH_CPUS"], "-n", "4",
        "--master-lcore", "24", f"--huge-dir={huge_dir}", f"--file-prefix={prefix}", "--",
        "-d", config["DUT_AF_XDP"], "-D", config["DUT_DPDK"], "-Q", "0", "-N", "-z",
        "-f", str(INPUTS / "af_xdp_kern.o"), "-P", "xdp_sock_prog", "-C",
        "simple_forward,simple_forward", "-L", "2", "-R", "10", "-v", "-t", str(duration + 45)]
    write(raw / "idle-manager-command.json", command)
    return start(raw, "manager", command, menv)

def wait_generator(generator_dir, processes):
    pause_until(lambda: (generator_dir / "ready").exists(), 35, processes)

def kernel_or_idle(directory, bound, duration, config, env):
    iface, pci = config["DUT_DPDK"], config["DUT_DPDK_PCI"]
    raw, gendir = directory / "raw", directory / "generator"
    state = raw / "state"
    state.mkdir(parents=True)
    gendir.mkdir()
    manager = generator = None
    tcp = ()
    errors = []
    data = {}
    os.environ.update({k: v for k, v in env.items() if k.startswith("BENCH_")})
    try:
        for name in ("hugepages", "xdp", "cpu"):
            state_command(name, "snapshot", state, env)
        state_command("cpu", "prepare", state, env)
        state_command("hugepages", "prepare", state, env)
        node = Path(f"/sys/devices/system/node/node{config['GEN_NUMA']}/hugepages/hugepages-2048kB")
        if int((node / "nr_hugepages").read_text()) < 2048:
            (node / "nr_hugepages").write_text("2048\n")
        if int((node / "free_hugepages").read_text()) < 2048:
            raise RuntimeError("Existing capacitygen profile needs 2048 free generator-local pages")
        prepare(directory, config, VARIANT)
        if bound:
            manager = idle_manager(directory, config, env, duration)
            pause_until(lambda: "Cross-chain IPC ready: mode=o2a" in
                        (raw / "manager.log").read_text(errors="replace"), 30, (manager,))
            for dev in (config["DUT_AF_XDP"], iface):
                run("bash", str(HARNESS / "bench/common/xdp.sh"),
                    "mark-owned", str(state), dev, env=env)
        argv = generator_argv(config, VARIANT, INPUTS / "bench_capacitygen", 64, 0.001,
            duration, 5, gendir, state / "hugetlbfs", f"bench_e1_zero_{os.getpid()}_{directory.name}",
            generator_mode_arguments(env, VARIANT, raw, 64))
        write(directory / "metadata.json", {"generator_argv": argv,
            "manager_argv": read(raw / "idle-manager-command.json") if bound else None})
        write(raw / "generator-command.json", argv)
        generator = start(raw, "pointgen", argv, env)
        wait_generator(gendir, (generator,))
        tcp = start_tcp(directory)
        wait_tcp(directory, tcp, 5)
        verify_no_pause(state)
        before = snapshot(raw, "measurement-before", iface, pci)
        tcp_before = tcp_socket(raw, "before")
        (gendir / "start").touch()
        pause_until(lambda: (gendir / "measurement-complete").exists(), duration + 10,
                    (generator, *tcp))
        tcp_after = tcp_socket(raw, "after")
        after = snapshot(raw, "measurement-after", iface, pci)
        data.update(tcp=socket_rate(tcp_before, tcp_after), before=before, after=after,
                    window=[(gendir / s).stat().st_mtime for s in ("start", "measurement-complete")],
                    tcp_samples=[tcp_before, tcp_after])
        if generator.wait(timeout=10):
            raise RuntimeError("Generator did not finish successfully")
        gen = read(gendir / "result.json")
        data["xpm_offered_mpps"] = 0 if bound else None
        if gen["offered_packets"] or gen["warmup_offered_packets"]:
            raise RuntimeError("Idle generator sent controlled benchmark traffic")
        data["zero_offered_audit"] = True
    finally:
        for proc in (*reversed(tcp), generator, manager):
            try:
                stop(proc)
            except Exception as error:
                errors.append(str(error))
        for action in (lambda: restore(state),
                       lambda: state_command("xdp", "restore", state, env),
                       lambda: state_command("hugepages", "restore", state, env),
                       lambda: state_command("cpu", "restore", state, env)):
            try:
                action()
            except Exception as error:
                errors.append(str(error))
        try:
            runtime = clean_point(directory, RESULTS)
            write(raw / "runtime-cleanup.json", runtime)
            if any(row["status"] not in ("removed", "absent") for row in runtime):
                raise RuntimeError("Owned DPDK runtime state remained active")
        except Exception as error:
            errors.append(str(error))
        write(raw / "cleanup-e1.json", {"errors": errors})
        if errors:
            raise RuntimeError(f"RESTORATION FAILED: {errors}")
    if bound:
        manager_log = (raw / "manager.log").read_text(errors="replace")
        xsk_signals = re.findall(r"zero-copy active: (yes|no)", manager_log)
        if xsk_signals != ["yes", "yes"] or not re.search(r"RX Queue:\s+0", manager_log):
            raise RuntimeError(f"Idle zero-copy socket evidence missing: {xsk_signals}")
        if not any('"xdp_pass_rules":true' in line and "5201" in line for line in manager_log.splitlines()):
            raise RuntimeError("Idle TCP pass-rule readback missing")
        if not re.search(r'"unaccounted":0,"overcounted":0', manager_log):
            raise RuntimeError("Idle XPM frame shutdown audit missing or failed")
    return data

def loaded_case(directory, label, repeat, duration, rate, config, env):
    iface, pci = config["DUT_DPDK"], config["DUT_DPDK_PCI"]
    tcp = ()
    point = None
    data = {}
    raw = directory / "e1-observation"
    raw.mkdir()
    gendir = directory / "generator"
    command = [sys.executable, str(HARNESS / "bench/paper/run_point.py"),
        "--variant", VARIANT, "--frame-size", "64", "--offered-pps", str(rate),
        "--duration", str(duration), "--repetition", str(repeat), "--load-label", label,
        "--output", str(directory)]
    write(raw / "command.json", command)
    try:
        if label in "EF":
            tcp = start_tcp(directory)
            wait_tcp(raw, tcp, 5)
        point = start(raw, "point", command, env)
        pause_until(lambda: (gendir / "start").exists(), 95, (point, *tcp))
        tcp_before = tcp_socket(raw, "before") if tcp else None
        before = snapshot(raw, "measurement-before", iface, pci)
        pause_until(lambda: (gendir / "measurement-complete").exists(), duration + 10,
                    (point, *tcp))
        tcp_after = tcp_socket(raw, "after") if tcp else None
        after = snapshot(raw, "measurement-after", iface, pci)
        data.update(before=before, after=after, tcp_samples=[tcp_before, tcp_after],
                    window=[(gendir / name).stat().st_mtime for name in ("start", "measurement-complete")])
        if tcp:
            data["tcp"] = socket_rate(tcp_before, tcp_after)
        code = point.wait(timeout=55)
        if code:
            raise RuntimeError(f"Existing XPM point harness returned {code}; see {raw / 'point.log'}")
        result = read(directory / "point.json")
        data.update(xpm_offered_mpps=result["offered_mpps"], xpm_delivered_mpps=result["rx_mpps"],
                    xpm_loss_pct=result["loss_pct"], xpm_rx_packets=result["received_packets"],
                    xpm_p99_us=result.get("latency_p99_us"))
        if not all(result[key] for key in ("correctness_pass", "generator_rate_pass", "cleanup_verified")):
            raise RuntimeError("Existing point audits were not all clean")
        if not read(directory / "raw/zero-copy-audit.json")["passed"]:
            raise RuntimeError("Existing zero-copy audit failed")
        if len(re.findall(r"AF_XDP socket created on .* queue 0", (directory / "raw/manager.log").read_text())) != 2:
            raise RuntimeError("Q0 XSK binding missing from manager log")
        if abs(data["xpm_offered_mpps"] * 1e6 / rate - 1) > MATCH_TOLERANCE:
            raise RuntimeError("Measured XPM input outside prespecified offered-rate tolerance")
    finally:
        for proc in reversed(tcp):
            stop(proc)
        if point is not None:
            if point.poll() is None:
                try:
                    point.wait(timeout=55)
                except subprocess.TimeoutExpired:
                    raise RuntimeError("Point controller exceeded cleanup deadline; verify state before continuing")
            if (directory / "raw/state").exists():
                verify_restoration(directory, VARIANT)
            cleanup = clean_point(directory, RESULTS)
            write(raw / "runtime-cleanup.json", cleanup)
            if any(row["status"] not in ("removed", "absent") for row in cleanup):
                raise RuntimeError("Old point runtime state remained active")
    return data

def qualify_counters(data, label, duration):
    bound, loaded, destination = CONDITIONS[label]
    before, after = data.pop("before"), data.pop("after")
    if tcp_queue.parse_channels(before["channels"]) != 2 or tcp_queue.parse_channels(after["channels"]) != 2:
        raise ValueError("Target port lost its exact two-channel configuration")
    if before["irq"] != after["irq"] or set(before["irq"]) != {"0", "1"}:
        raise ValueError("IRQ mapping missing or changed during point")
    if any(details["affinity"] != str(QUEUE_CPU) for details in before["irq"].values()):
        raise ValueError(f"Queue effective affinity drift: {before['irq']}")
    for state in (before, after):
        attached = bool(re.search(r"\b(?:driver|generic|offload)\s+id\b", state["xdp"]))
        if attached != bound:
            raise ValueError(f"XDP attachment differs from requested condition: {state['xdp']}")
    counters = {}
    for q in (0, 1):
        for key in (f"rx{q}_packets", f"rx{q}_xsk_packets", f"rx{q}_xdp_drop",
                    f"rx{q}_xsk_xdp_drop", f"rx{q}_xsk_xdp_redirect", f"rx{q}_buff_alloc_err"):
            counters[key] = after["queues"][key] - before["queues"][key] if (
                key in before["queues"] and key in after["queues"]) else None
    k = "rx_out_of_buffer"
    counters[k] = after["queues"][k] - before["queues"][k] if k in before["queues"] and k in after["queues"] else None
    if any(v is not None and v < 0 for v in counters.values()):
        raise ValueError("An mlx5 queue counter reset during measurement")
    q0_linux, q1_linux, q0_xsk, q1_xsk = (counters[k] for k in
        ("rx0_packets", "rx1_packets", "rx0_xsk_packets", "rx1_xsk_packets"))
    if q1_xsk != 0:
        raise ValueError("Q1 shows unexpected AF_XDP traffic")
    redirects = counters["rx0_xsk_xdp_redirect"]
    if bound and loaded and (redirects is None or redirects < 0.95 * data["xpm_rx_packets"]):
        raise ValueError("Q0 does not show the XPM AF_XDP redirect traffic")
    if destination is not None:
        if destination == 1 and q1_linux < 20:
            raise ValueError("TCP to Q1 did not show the expected ordinary RX counters")
        if destination == 0 and (q1_linux > max(40, (q0_xsk + q0_linux) * 0.001)
                                 or q0_xsk + q0_linux < 20):
            raise ValueError("TCP to Q0 did not show the expected RX counters")
        if not loaded and bound and counters["rx0_xsk_xdp_redirect"] > max(32, (q0_xsk + q1_linux) * 0.0001):
            raise ValueError("Idle TCP was unexpectedly redirected to XPM")
        samples = data["tcp_samples"]
        windows = data["window"]
        data["tcp"]["offsets_from_generator_seconds"] = [sample["wall"] - window
                                                          for sample, window in zip(samples, windows)]
        if max(map(abs, data["tcp"]["offsets_from_generator_seconds"])) > 0.250:
            raise ValueError("TCP receiver samples and generator window differ by over 250 ms")
        if abs(data["tcp"]["receiver_seconds"] - duration) > 0.300:
            raise ValueError("TCP receiver window is outside measurement length tolerance")
    data.update(irq=before["irq"], counters=counters, queue_count=2, xpm_bound_queue=0 if bound else None,
                socket_mode="zero-copy" if bound else None, tcp_actual_queue=destination)

def validate_idle_host(config, env):
    routes = run("ip", "-o", "route", "show", "default")
    for role in ("DUT_DPDK", "DUT_AF_XDP", "GEN_DPDK", "GEN_AF_XDP"):
        iface = config[role]
        if f" dev {iface} " in f" {routes} ":
            raise RuntimeError(f"Benchmark interface {iface} is in a default route")
        actual_pci = Path(f"/sys/class/net/{iface}/device").resolve().name
        if actual_pci != config[f"{role}_PCI"]:
            raise RuntimeError(f"Incorrect PCI mapping {iface}: {actual_pci}")
    result = subprocess.run(["pgrep", "-x", "onvm_mgr|onvm_mgr_combin|bench_capacityg|iperf3"],
                            capture_output=True, text=True)
    if result.returncode != 1:
        raise RuntimeError("Benchmark processes remain or idle check failed")
    state_command("xdp", "assert-clean", CAMPAIGN / "e1", env)

def historical_manifest():
    m = read(INPUTS / "inputs-manifest.json")
    for name, expected in m["sha256"].items():
        with (INPUTS / name).open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest() if sys.version_info >= (3, 11) else hashlib.sha256(stream.read()).hexdigest()
        if actual != expected:
            raise RuntimeError(f"Frozen input changed: {name}")
    return m

def execute(session, cases, repeats, duration, rate, qualification):
    session.mkdir()
    manifest = historical_manifest()
    config = parse_env(INPUTS / "paired.env")
    env = env_for(config)
    net = session / "net"
    manifest.update(kernel=run("uname", "-r").strip(),
         harness_git=run("git", "-c", f"safe.directory={HARNESS}", "-C", str(HARNESS), "rev-parse", "HEAD").strip(),
         rate_pps=rate, offered_rate_matching_tolerance=MATCH_TOLERANCE, warmup_seconds=5,
         duration_seconds=duration, repeats=repeats, queue_cpu=QUEUE_CPU, tcp_client_cpu=TCP_CLIENT_CPU,
         frames_including_fcs=64, qualification=qualification, configuration=config)
    write(session / "manifest.json", manifest)
    rows = []
    write(session / "runs.json", rows)
    default = run("ip", "-o", "route", "show", "default")
    try:
        validate_idle_host(config, env)
        run("bash", str(HARNESS / "bench/p5/coexist_net.sh"), "setup", "--pair", "dpdk",
            "--tcp-queue", str(QUEUE_CPU), "--state", str(net), env=env)
        for repeat in range(1, repeats + 1):
            order = list(cases)
            if not qualification:
                random.Random(212019 + repeat).shuffle(order)
            for label in order:
                bound, loaded, queue = CONDITIONS[label]
                run_id = f"{len(rows)+1:03d}-r{repeat}-{label}"
                directory = session / run_id
                directory.mkdir()
                record = {"run_id": run_id, "repeat": repeat, "condition": label,
                          "start_utc": datetime.now(timezone.utc).isoformat(), "valid": False,
                          "status": "running"}
                rows.append(record)
                write(session / "runs.json", rows)
                print(f"START {run_id}", flush=True)
                try:
                    gate_memory()
                    enable_queue(net, 0 if queue is None else queue)
                    data = loaded_case(directory, label, repeat, duration, rate, config, env) if loaded else (
                        kernel_or_idle(directory, bound, duration, config, env))
                    qualify_counters(data, label, duration)
                    record.update(data, valid=True, status="valid")
                except Exception as error:
                    record.update(error=str(error), status="invalid")
                    raise
                finally:
                    write(directory / "result-e1.json", record)
                    write(session / "runs.json", rows)
                    print(f"DONE {run_id} {record['status']}", flush=True)
                validate_idle_host(config, env)
                time.sleep(2)
    finally:
        if (net / "coexist-net.json").exists():
            (session / "network-restore.log").write_text(run("bash", str(HARNESS / "bench/p5/coexist_net.sh"),
                "restore", "--state", str(net), env=env))
        validate_idle_host(config, env)
        if default != run("ip", "-o", "route", "show", "default"):
            raise RuntimeError("Default route changed")
        write(session / "cleanup.json", {"restored": True})

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qualify", choices=("AB", "CD", "D", "DGEF", "GEF", "EF"))
    parser.add_argument("--qualification-rate", type=int, default=100_000)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("The existing isolated hardware setup requires root")
    os.sched_setaffinity(0, {0})
    resource.setrlimit(resource.RLIMIT_MEMLOCK, (resource.RLIM_INFINITY, resource.RLIM_INFINITY))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    os.environ.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="safe.directory",
                      GIT_CONFIG_VALUE_0=str(HARNESS))
    parent = CAMPAIGN / "e1" / ("qualification" if args.qualify else "raw")
    session = parent / datetime.now(timezone.utc).strftime("E1-%Y%m%dT%H%M%SZ")
    print(f"SESSION {session}", flush=True)
    with hardware_lock():
        parent.mkdir(parents=True, exist_ok=True)
        execute(session, args.qualify or "ABCDEFG", 1 if args.qualify else 3,
                5 if args.qualify else 30, args.qualification_rate if args.qualify else RATE, bool(args.qualify))

if __name__ == "__main__":
    main()
