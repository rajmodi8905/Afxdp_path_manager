#!/usr/bin/env python3
"""Measure one already-started DUT using a sequenced DPDK generator.

Called only by the existing transactional architecture launchers. Their EXIT
traps retain responsibility for restoring host state. A campaign wrapper must
publish point.json only after the launcher and its cleanup return successfully.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import select
import signal
import stat
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bench/common"))
from metadata import parse_env
from result_writer import parse_perf
sys.path.insert(0, str(ROOT / "bench/efficiency"))
from collect import cpu_snapshot, softirq_snapshot, task_snapshot, cpu_deltas, softirq_delta, parse_cpu_set

VARIANTS = {
    "xdp_tx": ("GEN_AF_XDP", "GEN_AF_XDP", "DUT_AF_XDP", 1, 1, 0),
    "dpdk_l2fwd": ("GEN_DPDK", "GEN_DPDK", "DUT_DPDK", 2, 2, 0),
    "testpmd_io": ("GEN_DPDK", "GEN_AF_XDP", "DUT_DPDK", 17, 17, 0),
    "testpmd_macswap": ("GEN_DPDK", "GEN_DPDK", "DUT_DPDK", 20, 20, 0),
    "xdpsock_l2fwd": ("GEN_AF_XDP", "GEN_AF_XDP", "DUT_AF_XDP", 18, 18, 0),
    "modern_afxdp_io": ("GEN_DPDK", "GEN_AF_XDP", "DUT_DPDK", 19, 19, 0),
    "modern_afxdp_macswap": ("GEN_DPDK", "GEN_AF_XDP", "DUT_DPDK", 21, 21, 0),
    "modern_afxdp_loop": ("GEN_AF_XDP", "GEN_AF_XDP", "DUT_AF_XDP", 22, 22, 0),
    "combined_manager_native_only": ("GEN_AF_XDP", "GEN_AF_XDP", "DUT_AF_XDP", 3, 3, 1),
    "flash_vanilla": ("GEN_AF_XDP", "GEN_AF_XDP", "DUT_AF_XDP", 5, 5, 1),
    "combined_manager_onvm_only": ("GEN_DPDK", "GEN_DPDK", "DUT_DPDK", 7, 7, 2),
    "upstream_open_netvm": ("GEN_DPDK", "GEN_DPDK", "DUT_DPDK", 8, 8, 2),
    "upstream_onvm_af_xdp": ("GEN_DPDK", "GEN_DPDK", "DUT_DPDK", 12, 12, 2),
    "kni_physical_recirculation": ("GEN_DPDK", "GEN_AF_XDP", "DUT_DPDK", 10, 11, 4),
    "zero_copy_ipc_o2a": ("GEN_DPDK", "GEN_AF_XDP", "DUT_DPDK", 4, 4, 4),
    # Experiment P4: same topology and hop count as the O2A chain.
    "onvm_native_adapter": ("GEN_DPDK", "GEN_AF_XDP", "DUT_DPDK", 13, 13, 4),
    "onvm_native_adapter_fused": ("GEN_DPDK", "GEN_AF_XDP", "DUT_DPDK", 14, 14, 4),
    # P5: native-to-ONVM crossing, the mirror of O2A (enters Port 0, leaves Port 1).
    "zero_copy_ipc_a2o": ("GEN_AF_XDP", "GEN_DPDK", "DUT_AF_XDP", 15, 15, 4),
    # P5 E5 at throughput: O2A ports, IPv4/UDP generator mode (no hop field).
    "e5_throughput_o2a": ("GEN_DPDK", "GEN_AF_XDP", "DUT_DPDK", 16, 16, 0),
    # The same scan, encrypt and monitor chain on the native-function adapter.
    "e5_adapter_dedicated": ("GEN_DPDK", "GEN_AF_XDP", "DUT_DPDK", 23, 23, 0),
    "e5_adapter_fused": ("GEN_DPDK", "GEN_AF_XDP", "DUT_DPDK", 24, 24, 0),
}
E5_ADAPTERS = ("e5_adapter_dedicated", "e5_adapter_fused")
E5_VARIANTS = ("e5_throughput_o2a", *E5_ADAPTERS)
CROSSING_VARIANTS = ("zero_copy_ipc_o2a", "zero_copy_ipc_a2o", "e5_throughput_o2a")
GENERATOR_ERRORS = (
    "duplicates", "out_of_order_packets", "malformed_packets", "wrong_path_id",
    "wrong_hop_count", "wrong_mac", "bad_timestamps", "recirculation_tx_drops",
    "generator_rx_missed", "generator_rx_nombuf", "generator_rx_errors",
    "generator_tx_errors", "tx_allocation_failures", "sample_overflow",
    "generator_physical_tx_shortfall",
)
OWNERSHIP_ERRORS = (
    "invalid_frame_returns", "duplicate_frame_returns", "wrong_slice_returns",
    "illegal_frame_transitions", "kernel_rx_invalid_descs", "kernel_tx_invalid_descs",
)


def save(path, data):
    Path(path).write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


def audit_native_stages(records, expected, delivered):
    """Verify real NF instances and counters without rejecting valid DUT loss."""
    audits=[r for r in records if r.get('native_only_audit')]
    stages={}
    for record in records:
        if 'native_nf' in record:
            key=record['native_nf']
            if key not in stages or record.get('rx_packets',0)>=stages[key].get('rx_packets',0):
                stages[key]=record
    errors=[]
    if not audits or audits[-1].get('passed') is not True or audits[-1].get('native_nf_instances')!=expected:
        errors.append('native NF instance audit mismatch')
    if set(stages)!=set(range(expected)):
        errors.append('native NF stage counter identities mismatch')
    for key,record in stages.items():
        if any(record.get(field,-1)<delivered for field in ('rx_packets','tx_packets','benchmark_packets')):
            errors.append(f'native NF {key} does not cover delivered controlled packets')
        if record.get('benchmark_hop_failures')!=0:
            errors.append(f'native NF {key} benchmark hop failure')
    return errors,dict(expected_native_nfs=expected,delivered_controlled_packets=delivered,
                       worker_audit=audits[-1] if audits else None,stages=list(stages.values()))


def generator_errors(result, expected_duration, raw_samples):
    errors = [field for field in GENERATOR_ERRORS if result.get(field) != 0]
    duration = result.get("duration_seconds", 0)
    if not isinstance(duration, (float, int)) or not math.isfinite(duration) or duration <= 0:
        return errors + ["invalid generator duration"]
    if abs(duration - expected_duration) > 0.05:
        errors.append("generator interval differs from requested interval")
    offered, received = result.get("offered_packets", -1), result.get("received_packets", -1)
    if not isinstance(offered, int) or not isinstance(received, int) or not 0 <= received <= offered or offered == 0:
        errors.append("invalid generator counts")
    if len(raw_samples) != result.get("latency_samples"):
        errors.append("raw latency sample count mismatch")
    if any(not math.isfinite(value) or value < 0 for value in raw_samples):
        errors.append("invalid raw latency sample")
    if received and not raw_samples:
        errors.append("missing latency samples")
    return errors


def percentile(values, fraction):
    if not values:
        return None
    position = (len(values)-1)*fraction
    left, right = math.floor(position), math.ceil(position)
    return values[left] + (values[right]-values[left])*(position-left)


def perf_acknowledged(message):
    # This perf version writes a NUL-terminated acknowledgement to the pipe.
    return message.rstrip(b"\0\r\n") == b"ack"


def audit_sequence_bitmap(blob, result):
    warmup=result["warmup_offered_packets"]
    measured=result["offered_packets"]
    total=warmup+measured
    if len(blob)!=(total+7)//8:
        return ["received-sequence bitmap length mismatch"]
    bits=int.from_bytes(blob,"little")
    if bits>>total:
        return ["received-sequence bitmap contains unsent identities"]
    if ((bits & ((1<<warmup)-1)).bit_count()!=result["warmup_received_packets"] or
        (bits>>warmup).bit_count()!=result["received_packets"]):
        return ["raw unique sequence identities do not reconcile with receive counters"]
    return []


def command(arguments, **kwargs):
    return subprocess.run([str(value) for value in arguments], check=True, **kwargs)


RX_SERIES_FILE = "rx-series.csv"


def rx_series_arguments(environment, raw):
    """Opt-in receive-counter time series (NF-failure timeline, E6).

    BENCH_RX_SERIES=1 makes the generator append its cumulative offered and
    received counters, stamped with CLOCK_REALTIME, to raw/rx-series.csv every
    BENCH_RX_SERIES_INTERVAL_MS milliseconds (default 100). Unset, this returns
    no arguments and the generator command is exactly the historical one.
    """
    if environment.get("BENCH_RX_SERIES") != "1":
        return []
    interval = int(environment.get("BENCH_RX_SERIES_INTERVAL_MS", "100"))
    if not 10 <= interval <= 1000:
        raise RuntimeError("BENCH_RX_SERIES_INTERVAL_MS must be within 10..1000")
    return ["--rx-series", str(Path(raw)/RX_SERIES_FILE), "--rx-series-interval-ms", str(interval)]


NIC_SERIES_FILE = "nic-series.jsonl"
INGRESS_PROFILE_FILES = ("ingress-series.csv", "ingress-threads.csv")


def nic_series_command(environment, raw, config):
    """Opt-in NIC counter time series (P2 ingress diagnosis).

    BENCH_NIC_SERIES=1 runs bench/common/nic_series.py on the controller CPU
    for the measurement window: `ethtool -S` of both DUT ports every
    BENCH_NIC_SERIES_INTERVAL_MS (default 100) plus /proc/softirqs and the
    /proc/stat rows of the DUT CPUs, into raw/nic-series.jsonl, stamped with
    CLOCK_MONOTONIC like the manager's ingress series. Unset, returns None
    and the measurement is exactly the historical one.
    """
    if environment.get("BENCH_NIC_SERIES") != "1":
        return None
    interval = int(environment.get("BENCH_NIC_SERIES_INTERVAL_MS", "100"))
    if not 10 <= interval <= 1000:
        raise RuntimeError("BENCH_NIC_SERIES_INTERVAL_MS must be within 10..1000")
    queues = environment.get("BENCH_NIC_SERIES_QUEUES", "0")
    if not all(part.isdigit() for part in queues.split(",")):
        raise RuntimeError("BENCH_NIC_SERIES_QUEUES must be a comma-separated queue list")
    return [sys.executable, str(ROOT/"bench/common/nic_series.py"),
            "--output", str(Path(raw)/NIC_SERIES_FILE),
            "--interval-ms", str(interval), "--queues", queues,
            "--cpus", config["DUT_BENCH_CPUS"], "--softirqs",
            config["DUT_AF_XDP"], config["DUT_DPDK"]]


def compress_ingress_profile(raw):
    """gzip the manager's streamed ingress series (instrumented build only);
    returns {file: sha256 of the compressed file}."""
    import gzip, shutil
    written = {}
    for name in INGRESS_PROFILE_FILES:
        source = Path(raw)/name
        if not source.exists():
            continue
        target = source.with_name(name + ".gz")
        with source.open("rb") as plain, gzip.open(target, "wb", compresslevel=6) as packed:
            shutil.copyfileobj(plain, packed)
        source.unlink()
        written[target.name] = hashlib.sha256(target.read_bytes()).hexdigest()
    profile = Path(raw)/"ingress-profile.json"
    if profile.exists():
        written[profile.name] = hashlib.sha256(profile.read_bytes()).hexdigest()
    return written
def generator_mode_arguments(environment, variant, raw, frame_size):
    """Opt-in P5 capacitygen options; [] keeps the historical command.

    BENCH_GEN_PROMISCUOUS=rx|none limits DPDK promiscuous mode (E4: the
    generator's transmit-only port must leave Linux TCP to the kernel).
    The E5_VARIANTS select the IPv4/UDP mode with payload files written by
    bench/p5/e5_traffic.py into raw/e5-traffic/.
    """
    extra = []
    mode = environment.get("BENCH_GEN_PROMISCUOUS", "")
    if mode:
        if mode not in ("all", "rx", "none"):
            raise RuntimeError("BENCH_GEN_PROMISCUOUS must be all, rx or none")
        extra += ["--promiscuous", mode]
    lead_rate, lead_ms = (environment.get(name, "") for name in ("BENCH_GEN_LEAD_RATE_PPS", "BENCH_GEN_LEAD_MS"))
    if lead_rate or lead_ms:
        # Test of the driver's copying state: warm up and start at another rate.
        # The requested rate stays the mean over the measurement.
        if not lead_rate.isdigit() or not lead_ms.isdigit() or not int(lead_rate) or not int(lead_ms):
            raise RuntimeError("BENCH_GEN_LEAD_RATE_PPS and BENCH_GEN_LEAD_MS go together and must be positive")
        extra += ["--lead-rate-pps", lead_rate, "--lead-ms", lead_ms]
    if variant in E5_VARIANTS:
        sys.path.insert(0, str(ROOT / "bench/p5"))
        import e5_traffic
        extra += e5_traffic.prepare_generator_files(
            Path(raw) / "e5-traffic", frame_size,
            environment.get("BENCH_E5_SIGNATURE", "E5-BLOCK"),
            environment.get("BENCH_E5_BLOCKED_FLOWS", e5_traffic.DEFAULT_BLOCKED_FLOWS),
            second=environment.get("BENCH_E5_SECOND_NF", "aes_encrypt"),
            scan_bytes=int(environment["BENCH_E5_SCAN_BYTES"]) if environment.get("BENCH_E5_SCAN_BYTES") else None)
    return extra


def proc_stat(pid):
    try:
        text = Path(f"/proc/{pid}/stat").read_text()
    except (FileNotFoundError, ProcessLookupError):
        return None
    fields = text[text.rfind(")")+2:].split()
    return {"state": fields[0], "start": fields[19],
            "exit_code": int(fields[49]) if len(fields) > 49 else None}


def stop_owned(pid, registry, control_fifo=None):
    current = proc_stat(pid)
    if current is None:
        return
    if str(pid) not in registry or current["start"] != registry[str(pid)]:
        raise RuntimeError(f"refusing to signal unowned PID {pid}")
    if current["state"] != "Z":
        if control_fifo is not None:
            fd = os.open(control_fifo, os.O_WRONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
            try:
                if not stat.S_ISFIFO(os.fstat(fd).st_mode):
                    raise RuntimeError("Reference control path is not a FIFO")
                os.write(fd, b"quit\n")
            finally:
                os.close(fd)
        else:
            try:
                os.kill(pid, signal.SIGINT)
            except ProcessLookupError:
                return
    deadline = time.monotonic()+10
    while time.monotonic() < deadline:
        current = proc_stat(pid)
        if current is None:
            return
        if current["state"] == "Z":
            if current["exit_code"] != 0:
                raise RuntimeError(f"DUT PID {pid} exited with status {current['exit_code']}")
            return
        time.sleep(0.02)
    raise RuntimeError(f"DUT PID {pid} did not stop gracefully")


def descendants(roots):
    parents = {}
    for path in Path("/proc").glob("[0-9]*/status"):
        try:
            for line in path.read_text().splitlines():
                if line.startswith("PPid:"):
                    parents[int(path.parent.name)] = int(line.split()[1])
                    break
        except (OSError, ValueError):
            continue
    found = set(roots)
    while True:
        expanded = found | {pid for pid, parent in parents.items() if parent in found}
        if expanded == found:
            return sorted(found)
        found = expanded


def irq_snapshot(config):
    records = []
    for role in ("DUT_AF_XDP", "DUT_DPDK"):
        for entry in sorted(Path(f"/sys/class/net/{config[role]}/device/msi_irqs").glob("*")):
            affinity = Path(f"/proc/irq/{entry.name}/smp_affinity_list").read_text().strip()
            records.append({"role": role, "irq": int(entry.name), "cpus": affinity})
    return records


def constrain_threads(pids, budget):
    """Keep EAL helper threads as well as explicit workers in their CPU budget."""
    records=[]
    for pid in pids:
        for task in Path(f"/proc/{pid}/task").glob("[0-9]*"):
            tid=int(task.name)
            try:
                original=os.sched_getaffinity(tid)
                selected=original & budget
                if not selected:
                    raise RuntimeError(f"thread {tid} is assigned outside its CPU budget")
                os.sched_setaffinity(tid,selected)
            except ProcessLookupError:
                continue
            records.append({"pid":pid,"tid":tid,"original":sorted(original),
                            "measured":sorted(selected)})
    return records


def management_route(path):
    """The default route without its metric: NetworkManager adds 20000 to it while the Internet is unreachable."""
    return re.sub(r" metric \d+", "", path.read_text())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--duration", type=int, required=True)
    parser.add_argument("--frame-size", type=int, required=True)
    parser.add_argument("--rate-pps", type=int, required=True)
    parser.add_argument("--stop-pid", type=int, action="append", required=True)
    parser.add_argument("--retire-reflector", type=int)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("hardware point measurement requires root")
    output = args.output.resolve()
    if (ROOT/"bench/results").resolve() not in output.parents:
        parser.error("output must be under repository benchmark results")
    if not 1 <= args.duration <= 300 or not 64 <= args.frame_size <= 1518 or args.rate_pps <= 0:
        parser.error("invalid point settings")
    # Controller bookkeeping stays outside the declared DUT/generator CPU sets.
    os.sched_setaffinity(0, {0})
    metadata_path = output/"metadata.json"
    metadata = json.loads(metadata_path.read_text())
    variant = metadata["variant"]
    if variant not in VARIANTS:
        parser.error("variant excluded from the final non-IPC campaign")
    config = parse_env(Path(os.environ.get("BENCH_CONFIG", ROOT/"bench/config/amma.env")))
    capacity = os.environ.get("BENCH_CAPACITY_MODE") == "1"
    if capacity:
        sys.path.insert(0,str(ROOT/'bench/capacity'))
        import capacity_support
        from cpu_accounting import residency
    dut_cpus = parse_cpu_set(config["DUT_BENCH_CPUS"])
    gen_cpus = parse_cpu_set(config["GEN_BENCH_CPUS"])
    if dut_cpus & gen_cpus:
        raise RuntimeError("DUT and generator CPU sets overlap")
    if not {16,17,18} <= gen_cpus or config["GEN_NUMA"] != "2":
        raise RuntimeError("pointgen core/NUMA configuration requires requalification")
    registry = {}
    for line in (output/"raw/state/pids.tsv").read_text().splitlines():
        pid, start, *_ = line.split("\t")
        registry[pid] = start
    for pid in args.stop_pid:
        observed=proc_stat(pid)
        if observed is None or registry.get(str(pid))!=observed["start"]:
            raise RuntimeError(f"unowned or stale DUT PID {pid}")
    if args.retire_reflector:
        stop_owned(args.retire_reflector, registry)
    processes=descendants(args.stop_pid)
    dut_affinity=constrain_threads(processes,dut_cpus)
    executables=[]
    with (output/"raw/state/pids.tsv").open("a") as stream:
        for pid in processes:
            observed=proc_stat(pid)
            if observed is None: raise RuntimeError("DUT process disappeared before warmup")
            registry[str(pid)]=observed["start"]
            stream.write(f"{pid}\t{observed['start']}\tpaper-dut-component\n")
            executable=Path(f"/proc/{pid}/exe")
            executables.append({"pid":pid,"path":str(executable.resolve()),
                                "sha256":hashlib.sha256(executable.read_bytes()).hexdigest()})
    tx_role, rx_role, ingress_role, path_id, final_path, hops = VARIANTS[variant]
    if variant=='combined_manager_native_only':
        hops=int(os.environ.get('BENCH_NATIVE_NFS','1'))
        if not 1 <= hops <= 8:raise RuntimeError('native benchmark requires one to eight NFs')
    native_nfs = int(os.environ.get('BENCH_NATIVE_NFS', '2'))
    onvm_nfs = int(os.environ.get('BENCH_ONVM_NFS', '2'))
    if not 1 <= native_nfs <= 8 or not 1 <= onvm_nfs <= 8:
        raise RuntimeError('declared NF counts must be 1..8')
    if variant == 'combined_manager_onvm_only':
        hops = onvm_nfs
    if variant in ('upstream_open_netvm', 'upstream_onvm_af_xdp'):
        if not 1 <= onvm_nfs <= 4:
            raise RuntimeError('matched baseline chain lengths are limited to 1..4')
        hops = onvm_nfs
    if variant in ('zero_copy_ipc_o2a', 'zero_copy_ipc_a2o', 'onvm_native_adapter', 'onvm_native_adapter_fused'):
        hops = native_nfs + onvm_nfs
    recirculate = variant == "kni_physical_recirculation"
    kernel_pids=[]
    if recirculate:
        for entry in Path("/proc").glob("[0-9]*/comm"):
            try:
                if entry.read_text().strip()=="kni_single": kernel_pids.append(int(entry.parent.name))
            except OSError:
                continue
        if len(kernel_pids)!=1 or os.sched_getaffinity(kernel_pids[0])!={29}:
            raise RuntimeError("KNI kernel worker is not bound to the measured CPU 29")
    # Direct IPC preserves Ethernet bytes until the final MAC swap: its
    # reflected source is the original ingress destination, not egress NIC MAC.
    final_role = "DUT_AF_XDP" if recirculate else ingress_role
    generator_dir = output/"generator"
    generator_dir.mkdir()
    raw = output/"raw"
    command(["bash",ROOT/"bench/common/hugepages.sh","prepare",raw/"state"])
    gen_hp = Path(f"/sys/devices/system/node/node{config['GEN_NUMA']}/hugepages/hugepages-2048kB")
    gen_pages = 2048 if capacity else 256
    if int((gen_hp/"nr_hugepages").read_text()) < gen_pages:
        (gen_hp/"nr_hugepages").write_text(str(gen_pages)+'\n')
    if int((gen_hp/"free_hugepages").read_text()) < gen_pages:
        raise RuntimeError("generator-local hugepages unavailable")
    binary = ROOT/"bench/generator/pointgen/build/bench_pointgen"
    source = ROOT/'bench/generator/pointgen/main.c'
    if capacity:
        binary=Path(os.environ.get('BENCH_CAPACITY_GENERATOR',ROOT/'bench/generator/capacitygen/build/bench_capacitygen'))
        source=ROOT/'bench/generator/capacitygen/main.c'
        capacity_support.prepare(output,config,variant)
    mac = lambda role: Path(f"/sys/class/net/{config[role]}/address").read_text().strip()
    pci_roles = list(dict.fromkeys((tx_role, rx_role)))
    warmup = int(os.environ.get("BENCH_POINT_WARMUP_SECONDS", "5"))
    argv = ["taskset", "-c", config["GEN_BENCH_CPUS"], str(binary),
            "-l", "16-18", "-n", "4", "--master-lcore", "16"]
    if capacity:
        argv=["taskset","-c",config['GEN_BENCH_CPUS'],str(binary),
              "-l",config['GEN_BENCH_CPUS'],"-n","4","--master-lcore",config.get('BENCH_GEN_MASTER_CORE','23')]
    for role in pci_roles:
        argv += ["-w", config[role+"_PCI"]]
    argv += ["--socket-mem=0,0,4096,0" if capacity else "--socket-mem=0,0,512,0", "--huge-dir", str(raw/"state/hugetlbfs"),
             "--file-prefix", f"paper_gen_{os.getpid()}", "--",
             "--tx-device", config[tx_role+"_PCI"], "--rx-device", config[rx_role+"_PCI"],
             "--source", mac(rx_role), "--destination", mac(ingress_role),
             "--final-source", mac(final_role), "--output", str(generator_dir),
             "--duration", str(args.duration), "--warmup", str(warmup),
             "--frame-size", str(args.frame_size), "--rate-pps", str(args.rate_pps),
             "--path", str(path_id), "--final-path", str(final_path), "--hops", str(hops)]
    if recirculate:
        argv += ["--recirculate"]
    if capacity:
        argv += ['--queues',config['BENCH_GEN_QUEUES'],'--flows',config['BENCH_GEN_FLOWS']]
        argv += generator_mode_arguments(os.environ, variant, raw, args.frame_size)
        if variant in ("testpmd_io", "modern_afxdp_io"):
            argv += ["--preserve-mac"]
    rx_series = rx_series_arguments(os.environ, raw)
    argv += rx_series
    nic_series = nic_series_command(os.environ, raw, config)
    metadata.update({"generator_type": "multi-queue-sequenced-capacitygen" if capacity else "sequenced-dpdk-pointgen", "warmup_seconds": warmup,
                     "duration_seconds": args.duration, "capacity_claim": False,
                     "generator_command": argv, "generator_binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
                     "generator_source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                     "running_dut_executables":executables,
                     "generator_recirculation": "DPDK collector outside DUT" if recirculate else "none"})
    if rx_series:
        metadata["rx_series"] = {"file": "raw/"+RX_SERIES_FILE, "interval_ms": int(rx_series[-1]),
                                 "clock": "CLOCK_REALTIME", "source_sha256": hashlib.sha256(
                                     (ROOT/"bench/common/rx_series.h").read_bytes()).hexdigest()}
    if nic_series:
        metadata["nic_series"] = {"file": "raw/"+NIC_SERIES_FILE, "command": nic_series,
                                  "clock": "CLOCK_MONOTONIC", "source_sha256": hashlib.sha256(
                                      (ROOT/"bench/common/nic_series.py").read_bytes()).hexdigest()}
    if capacity:
        metadata['run'] = int(os.environ['BENCH_PAPER_REPETITION'])
    if os.environ.get('BENCH_IMPLEMENTATION_ROOT'):
        implementation=Path(os.environ['BENCH_IMPLEMENTATION_ROOT']).resolve()
        metadata['implementation_root']=str(implementation)
        metadata['implementation_git_sha']=subprocess.check_output(['git','-C',str(implementation),'rev-parse','HEAD'],text=True).strip()
    save(metadata_path, metadata)
    command(["ip", "route", "show", "default"], stdout=(raw/"paper-route-before.txt").open("w"))
    command(["bash",ROOT/"bench/common/counters.sh","--output",raw/"paper-nic-before.json",
             "--interfaces",*[config[role] for role in ("DUT_AF_XDP","DUT_DPDK","GEN_AF_XDP","GEN_DPDK")]],
            stdout=(raw/"paper-nic-before.log").open("w"))
    errors = []
    generator = perf = profiler = nic_sampler = None
    ctl_read, ctl_write = os.pipe()
    ack_read, ack_write = os.pipe()
    try:
        log = (raw/"pointgen.log").open("w")
        generator = subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT)
        with (raw/"state/pids.tsv").open("a") as stream:
            stream.write(f"{generator.pid}\t{proc_stat(generator.pid)['start']}\tpaper-generator\n")
        deadline = time.monotonic()+warmup+30
        while not (generator_dir/"ready").exists():
            if generator.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError("sequenced generator did not become ready")
            time.sleep(0.01)
        generator_affinity=constrain_threads(descendants([generator.pid]),gen_cpus)
        if capacity:
            capacity_support.verify_no_pause(raw/'state')
        if descendants(args.stop_pid)!=processes:
            raise RuntimeError("DUT process population changed during warmup")
        command(["bash",ROOT/"bench/common/counters.sh","--output",raw/"paper-nic-measurement-before.json",
                 "--interfaces",*[config[role] for role in ("DUT_AF_XDP","DUT_DPDK","GEN_AF_XDP","GEN_DPDK")]],
                stdout=(raw/"paper-nic-measurement-before.log").open("w"))
        save(raw/"paper-thread-affinity.json",{"dut":dut_affinity,"generator":generator_affinity})
        if nic_series:
            # Inherits the controller's CPU 0 affinity: outside both CPU sets.
            nic_sampler = subprocess.Popen(nic_series, stdout=(raw/"nic-series.log").open("w"),
                                           stderr=subprocess.STDOUT)
            with (raw/"state/pids.tsv").open("a") as stream:
                stream.write(f"{nic_sampler.pid}\t{proc_stat(nic_sampler.pid)['start']}\tnic-series\n")
        irqs_before = irq_snapshot(config)
        if any(not parse_cpu_set(entry["cpus"]) <= dut_cpus for entry in irqs_before):
            raise RuntimeError("DUT NIC IRQ work lies outside the measured CPU set")
        tasks_before = {pid: task_snapshot(pid) for pid in processes}
        kernel_before={pid:task_snapshot(pid) for pid in kernel_pids}
        events = "cycles,instructions,cache-references,cache-misses,context-switches,cpu-migrations,task-clock"
        if capacity:
            events += ',msr/mperf/,msr/tsc/'
        if os.environ.get('BENCH_PROFILE_EVENT'):
            sys.path.insert(0, str(ROOT / 'bench/review'))
            from perf_profile import Profile
            profiler = Profile(os.environ['BENCH_PROFILE_EVENT'], config['DUT_BENCH_CPUS'],
                               raw / 'function-profile')
            with (raw / 'state/pids.tsv').open('a') as stream:
                state = proc_stat(profiler.process.pid)
                if state is None:
                    raise RuntimeError('profiler exited during setup')
                stream.write(f"{profiler.process.pid}\t{state['start']}\tfunction-profiler\n")
        perf = subprocess.Popen(["perf", "stat", "-a", "-C", config["DUT_BENCH_CPUS"],
            "-x", ";", "-e", events, "-o", str(raw/"paper-perf.csv"), "-D", "-1",
            "--control", f"fd:{ctl_read},{ack_write}"], pass_fds=(ctl_read,ack_write),
            stdout=(raw/"paper-perf.log").open("w"), stderr=subprocess.STDOUT)
        with (raw/"state/pids.tsv").open("a") as stream:
            stream.write(f"{perf.pid}\t{proc_stat(perf.pid)['start']}\tpaper-perf\n")
        def perf_control(message):
            os.write(ctl_write,(message+"\n").encode())
            acknowledgement = os.read(ack_read,4096) if select.select([ack_read],[],[],10)[0] else b""
            if not perf_acknowledged(acknowledgement):
                raise RuntimeError(f"perf did not acknowledge {message}: {acknowledgement!r}")
        if profiler is not None:
            profiler.control('enable')
        perf_control("enable")
        enabled_ns = time.monotonic_ns()
        # Timestamp both /proc/stat snapshots at the same point in the read.
        # Keep the softirq reads and sampler teardown outside this interval.
        before_softirq = softirq_snapshot()
        before_cpu = cpu_snapshot()
        cpu_started_ns = time.monotonic_ns()
        (generator_dir/"start").touch()
        deadline = time.monotonic()+args.duration+10
        while not (generator_dir/"measurement-complete").exists():
            if generator.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError("generator measurement did not complete")
            for pid in args.stop_pid:
                state = proc_stat(pid)
                if state is None or state["state"] == "Z":
                    # Crash trials keep measuring. The trial still ends as failed.
                    if os.environ.get("BENCH_EXPECTED_NF_EXIT") == "1":
                        continue
                    raise RuntimeError(f"DUT PID {pid} exited during measurement")
            time.sleep(0.002)
        perf_control("disable")
        disabled_ns = time.monotonic_ns()
        after_cpu = cpu_snapshot()
        cpu_ended_ns = time.monotonic_ns()
        after_softirq = softirq_snapshot()
        if nic_sampler is not None:
            nic_sampler.send_signal(signal.SIGTERM)
        if profiler is not None:
            profiler.control('disable')
            profiler.stop()
            profile = profiler.metadata()
            if abs(profile['duration_seconds'] - args.duration) > args.duration * .01:
                raise RuntimeError('profiling window differs from generator interval by more than 1%')
            profile['perf_data_sha256'] = hashlib.sha256((raw / 'function-profile/perf.data').read_bytes()).hexdigest()
            save(raw / 'function-profile/metadata.json', profile)
        tasks_after = {pid: task_snapshot(pid) for pid in processes}
        kernel_after={pid:task_snapshot(pid) for pid in kernel_pids}
        if nic_sampler is not None and nic_sampler.wait(timeout=15) != 0:
            errors.append("NIC counter series failed")
        if descendants(args.stop_pid)!=processes:
            errors.append("DUT process population changed during measurement")
        for pid in processes:
            for tid,after in tasks_after[pid].items():
                before=tasks_before[pid].get(tid)
                if before and after["runtime_ns"]>before["runtime_ns"] and after["cpu"] not in dut_cpus:
                    errors.append(f"DUT thread {tid} ran outside the measured CPU budget")
        irqs_after = irq_snapshot(config)
        if any(not parse_cpu_set(entry["cpus"]) <= dut_cpus for entry in irqs_after):
            errors.append("DUT IRQ affinity moved outside the measured CPU set")
        perf.send_signal(signal.SIGINT)
        perf_status=perf.wait(timeout=10)
        (raw/"paper-perf.exitcode").write_text(str(perf_status)+"\n")
        if perf_status not in (0,130,-signal.SIGINT):
            raise RuntimeError(f"perf counter collection failed: {perf_status}")
        if generator.wait(timeout=15) != 0:
            raise RuntimeError("sequenced generator failed")
        for pid in args.stop_pid:
            control = raw / "reference-control.fifo"
            stop_owned(pid, registry, control_fifo=control if control.exists() else None)
        ingress_files = compress_ingress_profile(raw)
        if ingress_files:
            save(raw/"ingress-profile-files.json", ingress_files)
        for pid in processes:
            current=proc_stat(pid)
            if current is not None and current["state"]!="Z":
                errors.append(f"DUT component {pid} remains alive after shutdown")
        command(["bash",ROOT/"bench/common/counters.sh","--output",raw/"paper-nic-after.json",
                 "--interfaces",*[config[role] for role in ("DUT_AF_XDP","DUT_DPDK","GEN_AF_XDP","GEN_DPDK")]],
                stdout=(raw/"paper-nic-after.log").open("w"))
        counters = parse_perf(raw/"paper-perf.csv")
        result = json.loads((generator_dir/"result.json").read_text())
        samples = sorted(float(value) for value in (generator_dir/"latency-us.txt").read_text().splitlines())
        errors += generator_errors(result,args.duration,samples)
        if capacity:
            # Reordering is a measured forwarding property. Unique identities,
            # duplicates, frame/path integrity and collector errors still gate
            # validity; ordering is reported independently from those checks.
            errors=[error for error in errors if error!='out_of_order_packets']
        if capacity:
            errors += capacity_support.audit_flows(generator_dir,result,audit_sequence_bitmap,samples)
        else:
            errors += audit_sequence_bitmap((generator_dir/"received-sequences.bitset").read_bytes(),result)
        sampled_records=list(csv.DictReader((generator_dir/"latency-samples.csv").open()))
        if not capacity and len(sampled_records)!=len(samples):
            errors.append("raw sample identity count mismatch")
        elif not capacity and (any(int(row["sequence"])%result["sample_stride"] for row in sampled_records) or
              any(not result["warmup_offered_packets"] <= int(row["sequence"]) <
                  result["warmup_offered_packets"]+result["offered_packets"] for row in sampled_records) or
              len({int(row["sequence"]) for row in sampled_records})!=len(samples) or
              sorted(float(row["latency_us"]) for row in sampled_records)!=samples):
            errors.append("raw latency sample identity or value mismatch")
        hardware = json.loads((generator_dir/"hardware-accounting.json").read_text())
        offered_all = result["offered_packets"]+result["warmup_offered_packets"]
        received_all = result["received_packets"]+result["warmup_received_packets"]
        if hardware["primary_dpdk_tx_packets"] < offered_all:
            errors.append("DPDK TX counters do not cover submitted generator packets")
        before_nic=json.loads((raw/"paper-nic-measurement-before.json").read_text())
        after_nic=json.loads((raw/"paper-nic-after.json").read_text())
        def physical_delta(role,counter):
            key=config[role]
            left=before_nic["interfaces"][key]["ethtool"]["statistics"][counter]
            right=after_nic["interfaces"][key]["ethtool"]["statistics"][counter]
            if right<left: raise RuntimeError(f"physical NIC counter reset: {key} {counter}")
            return right-left
        if capacity:
            pause_deltas={role:{counter:physical_delta(role,counter) for counter in (
                'rx_pause_ctrl_phy','tx_pause_ctrl_phy')} for role in (
                'DUT_AF_XDP','DUT_DPDK','GEN_AF_XDP','GEN_DPDK')}
            save(raw/'paper-pause-counters.json',pause_deltas)
            if any(value for counters in pause_deltas.values() for value in counters.values()):
                errors.append('Ethernet PAUSE frames during no-PAUSE measurement')
        if result["physical_tx_packets_measured"]<result["offered_packets"]:
            errors.append("physical generator TX does not cover measured controlled packets")
        # Every AF_XDP socket must provide explicit healthy ownership counters.
        records = []
        manager_log = raw/"manager.log"
        if manager_log.exists():
            for line in manager_log.read_text(errors="replace").splitlines():
                try: entry=json.loads(line)
                except json.JSONDecodeError: continue
                if isinstance(entry,dict): records.append(entry)
        # Pass-rule readback lines (E4) also carry "port"; only socket stats count.
        sockets = [entry for entry in records if "port" in entry and not entry.get("xdp_pass_rules")]
        if variant=='combined_manager_native_only':
            stage_errors,stage_evidence=audit_native_stages(records,hops,received_all)
            errors+=stage_errors
            save(raw/'paper-native-stage-audit.json',dict(**stage_evidence,errors=stage_errors,passed=not stage_errors))
        if variant in {"combined_manager_native_only","combined_manager_onvm_only","kni_physical_recirculation",*CROSSING_VARIANTS}:
            if not sockets: errors.append("missing AF_XDP socket ownership evidence")
            for entry in sockets:
                for field in OWNERSHIP_ERRORS:
                    if entry.get(field) != 0: errors.append(f"socket {entry.get('port')}: {field}")
                if entry.get("zero_copy") is not True: errors.append("AF_XDP socket zero-copy inactive")
                role="DUT_AF_XDP" if entry.get("port")=="port0" else "DUT_DPDK"
                # Aggregate counters include ambient e-switch/kernel frames.
                # The independently sequenced controlled subset must be covered
                # by wire ingress; never label ambient excess as a bench loop.
                if (variant not in CROSSING_VARIANTS or role==ingress_role) and result["received_packets"]>physical_delta(role,"rx_packets_phy"):
                    errors.append("controlled received packets exceed physical NIC ingress")
        if os.environ.get('BENCH_REQUIRE_ZERO_COPY_AUDIT')=='1':
            sys.path.insert(0,str(ROOT/'bench/zerocopy'))
            from audit import audit_records
            audit_errors,audit_evidence=audit_records(records,variant,received_all,native_nfs,onvm_nfs)
            errors+=audit_errors
            save(raw/'zero-copy-audit.json',dict(**audit_evidence,errors=audit_errors,passed=not audit_errors))
        if os.environ.get('BENCH_REQUIRE_COPY_AUDIT') == '1':
            sys.path.insert(0, str(ROOT / 'bench/review'))
            from copy_audit import audit_records as copy_audit_records
            audit_errors, audit_evidence = copy_audit_records(records, received_all, args.frame_size)
            errors += audit_errors
            save(raw / 'copy-audit.json', dict(**audit_evidence, errors=audit_errors, passed=not audit_errors))
        e5_figures = None
        if variant in E5_VARIANTS:
            # P5: intentional policy filtering vs unintended loss.
            sys.path.insert(0, str(ROOT / 'bench/p5'))
            import accounting
            monitors = records
            if variant in E5_ADAPTERS:
                sys.path.insert(0, str(ROOT / 'bench/review'))
                from adapter_audit import json_lines
                monitors = [r for path in sorted(raw.glob('nf[0-9].log')) for r in json_lines(path)[0]]
                drops, drop_errors = accounting.payload_scan_drops(raw, 'nf1.log')
            else:
                drops, drop_errors = accounting.payload_scan_drops(raw)
            e5 = accounting.e5_accounting(result, drops, [r for r in monitors if 'native_monitor' in r],
                                          native_nfs)
            errors += drop_errors + e5['errors']
            e5_figures = e5['figures']
            save(raw / 'e5-accounting.json', dict(figures=e5_figures, errors=drop_errors + e5['errors'],
                                                   passed=not (drop_errors or e5['errors'])))
        if variant == 'upstream_onvm_af_xdp' or (variant == 'upstream_open_netvm'
                and os.environ.get('BENCH_MATCHED_BASELINES') == '1'):
            sys.path.insert(0, str(ROOT / 'bench/review'))
            from matched_baseline_audit import audit_records as matched_audit_records
            audit_errors, audit_evidence = matched_audit_records(
                records, raw, onvm_nfs, received_all, variant == 'upstream_onvm_af_xdp')
            errors += audit_errors
            save(raw / 'matched-baseline-audit.json', dict(**audit_evidence, errors=audit_errors, passed=not audit_errors))
        if variant in ('onvm_native_adapter', 'onvm_native_adapter_fused', *E5_ADAPTERS):
            sys.path.insert(0, str(ROOT / 'bench/review'))
            from adapter_audit import audit_records as adapter_audit_records
            audit_errors, audit_evidence = adapter_audit_records(
                records, raw, variant, received_all, args.frame_size)
            errors += audit_errors
            save(raw / 'adapter-audit.json', dict(**audit_evidence, errors=audit_errors, passed=not audit_errors))
        save(raw/"paper-physical-accounting.json",{
            "controlled_offered_measured":result["offered_packets"],
            "controlled_received_measured":result["received_packets"],
            "physical_deltas":{role:{counter:physical_delta(role,counter)
                for counter in ("rx_packets_phy","tx_packets_phy")}
                for role in ("DUT_AF_XDP","DUT_DPDK","GEN_AF_XDP","GEN_DPDK")},
            "manager_aggregate_records":sockets,
            "accounting_scope":"measured phase after warmup; sequence-validated controlled frames; aggregate ambient traffic retained separately"})
        if recirculate:
            if not result["received_packets"] <= result["recirculation_transitions"] <= result["offered_packets"]:
                errors.append("KNI physical transition accounting is inconsistent")
            stats=json.loads((raw/"dpdk-kni-stats.json").read_text())
            if not received_all <= stats["nf2_packets"] <= stats["nf1_packets"] <= offered_all:
                errors.append("KNI NF-stage accounting is inconsistent")
            if any(stats[field] for field in ("wrong_magic","wrong_path_id","wrong_hop_count","hop_failures")):
                errors.append("KNI NF validation failed")
        command(["ip","route","show","default"],stdout=(raw/"paper-route-after.txt").open("w"))
        if management_route(raw/"paper-route-before.txt") != management_route(raw/"paper-route-after.txt"):
            errors.append("management route changed")
        duration = result["duration_seconds"]
        metadata["actual_continuous_warmup_seconds"]=result["warmup_duration_seconds"]
        metadata["latency_definition"]=result["latency_definition"]
        save(metadata_path,metadata)
        offered, received = result["offered_packets"], result["received_packets"]
        # E5 filters by policy: loss is unintended loss over expected deliveries.
        expected = e5_figures["expected_packets"] if e5_figures else offered
        loss = (expected-received)*100/expected if expected else 100.0
        actual = offered/duration
        rate_error = abs(actual-args.rate_pps)*100/args.rate_pps
        cpu_duration=(cpu_ended_ns-cpu_started_ns)/1e9
        perf_duration=(disabled_ns-enabled_ns)/1e9
        if abs(cpu_duration-duration)>duration*.01 or abs(perf_duration-duration)>duration*.01:
            errors.append("collector window differs from generator interval by more than 1%")
        cpu = cpu_deltas(before_cpu,after_cpu,dut_cpus,cpu_duration)
        if capacity:
            cpu_residency=residency(raw/'paper-perf.csv',len(dut_cpus),perf_duration,result['timer_hz'])
            save(raw/'paper-cpu-residency.json',cpu_residency)
            save(raw/'paper-cpu-stat-snapshots.json',dict(before=before_cpu,after=after_cpu,
                duration_seconds=cpu_duration,
                tick_coverage_pct=cpu['total_ticks']*100/(os.sysconf('SC_CLK_TCK')*cpu_duration*len(dut_cpus))))
        efficiency = {"cpu":cpu,"network_softirqs":softirq_delta(before_softirq,after_softirq,dut_cpus),
            "tasks_before":tasks_before,"tasks_after":tasks_after,"irqs_before":irqs_before,
            "kni_kernel_tasks_before":kernel_before,"kni_kernel_tasks_after":kernel_after,
            "irqs_after":irqs_after,"perf":counters,"perf_enabled_monotonic_ns":enabled_ns,
            "perf_disabled_monotonic_ns":disabled_ns,"measured_generator_seconds":duration}
        efficiency.update(cpu_snapshot_seconds=cpu_duration,perf_window_seconds=perf_duration)
        save(raw/"paper-efficiency.json",efficiency)
        latencies={f"latency_{name}_us":percentile(samples,fraction) for name,fraction in
                   (("p50",.5),("p95",.95),("p99",.99),("p999",.999))}
        point={"schema_version":1,"benchmark":metadata["benchmark"],"variant":variant,
            "frame_size":args.frame_size,"duration_seconds":duration,
            "nf_count":hops,
            "requested_load_percent":float(os.environ.get("BENCH_REQUESTED_LOAD_PERCENT",actual*(args.frame_size+20)*8/1e9)),
            "offered_packets":offered,"expected_packets":expected,"received_packets":received,"correctness_pass":not errors,
            "generator":result['generator'],"generator_rate_error_pct":rate_error,
            "generator_rate_pass":rate_error<=1,"loss_pct":loss,"zero_loss":expected==received,
            "sustainable":not errors and rate_error<=1 and loss<=.01,
            "offered_mpps":actual/1e6,"rx_mpps":received/duration/1e6,
            "rx_wire_gbps":received/duration*(args.frame_size+20)*8/1e9,
            "latency_samples":len(samples),"sample_stride":result["sample_stride"],**latencies,
            "cycles_per_packet":counters["cpu_cycles"]/received if received else None,
            "cache_misses_per_packet":counters["cache_misses"]/received if received else None,
            "context_switches_per_million_packets":counters["context_switches"]*1e6/received if received else None,
            "active_core_equivalents":cpu["active_core_equivalents"],
            "aggregate_cpu_utilization_pct":cpu["active_core_equivalents"]*100,
            "dut_budget_utilization_pct":cpu["active_core_equivalents"]*100/len(dut_cpus),
            "generator_recirculation":metadata["generator_recirculation"],"errors":sorted(set(errors))}
        if e5_figures:
            point['e5_accounting'] = e5_figures
        if capacity:
            point.update(dut_queues=int(config['BENCH_QUEUE_COUNT']),generator_queues=result['queues'],
                         traffic_flows=result['flows'],capacity_mode=True)
            point.update({key:cpu_residency[key] for key in ('active_core_equivalents',
                         'aggregate_cpu_utilization_pct','dut_budget_utilization_pct')})
            point['cpu_accounting']=cpu_residency['method']
            point.update(out_of_order_packets=result['out_of_order_packets'],
                         ordering_preserved=result['out_of_order_packets']==0)
            point.update(ethernet_pause_disabled=True,
                         pause_control_frames=sum(value for counters in pause_deltas.values() for value in counters.values()))
            point['sustainable']=point['sustainable'] and point['ordering_preserved']
        point['instrumented_profile_run'] = profiler is not None
        if profiler is not None:
            point['profile_event'] = profiler.event
            point['profile_interval_seconds'] = profiler.metadata()['duration_seconds']
            point['profile_perf_data_sha256'] = profile['perf_data_sha256']
        save(output/"measurement-summary.json",point)
        print(json.dumps(point,sort_keys=True))
        return 0 if not errors else 1
    finally:
        try:
            if profiler is not None:
                profiler.stop()
        finally:
            try:
                for process in (perf,generator,nic_sampler):
                    if process is not None and process.poll() is None:
                        process.send_signal(signal.SIGINT)
                        try: process.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            process.terminate()
                            process.wait(timeout=10)
            finally:
                for descriptor in (ctl_read,ctl_write,ack_read,ack_write):
                    os.close(descriptor)


if __name__ == "__main__":
    raise SystemExit(main())
