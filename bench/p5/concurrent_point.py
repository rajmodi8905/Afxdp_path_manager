#!/usr/bin/env python3
"""Measure independent native and ONVM chains of one running manager at once (P5).

Called by bench/manager/combined/run.sh for the independent_concurrent variant
(AFXDP_CROSSCHAIN_MODE=off: native chain on Port 0, ONVM chain on Port 1, the
same core plan and IRQ placement as the O2A crossing). Its EXIT trap keeps
responsibility for host restoration, as with bench/paper/measure_point.py.

Two sequenced capacity generators run as separate DPDK processes on disjoint
generator cores and ports:

  native   GEN_AF_XDP -> DUT_AF_XDP -> native chain -> DUT_AF_XDP -> GEN_AF_XDP
  onvm     GEN_DPDK   -> DUT_DPDK   -> ONVM chain   -> DUT_DPDK   -> GEN_DPDK

BENCH_CONCURRENT_ACTIVE selects native, onvm or both (default both). The
"alone" points keep the manager, both chains, placement and generator layout
identical and only leave the other generator idle, so the difference between
alone and both is the cross-chain interference at that offered load.
The native generator sends --rate-pps; the ONVM generator sends
BENCH_CONCURRENT_ONVM_PPS (default: the same rate).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bench/paper"))
sys.path.insert(0, str(ROOT / "bench/common"))
sys.path.insert(0, str(ROOT / "bench/efficiency"))

# Disjoint generator layouts inside GEN_BENCH_CPUS (paired profile 1-22),
# NUMA node 2 TX cores first. Per chain: queues, TX cores, RX cores, master.
LAYOUT = {
    "native": dict(queues=5, tx=(16, 17, 18, 19, 20), rx=(1, 2, 3, 4, 5), master=6),
    "onvm": dict(queues=4, tx=(21, 22, 8, 9), rx=(7, 10, 11, 12), master=13),
}
# Split-IRQ E3 (sequencer --split-irq): CPU 22 becomes the DUT_DPDK queue IRQ
# core (DUT_BENCH_CPUS=22-31), so the ONVM generator's TX core 22 moves to a
# spare generator core. Both DUT ports otherwise share one softirq core (23),
# which caps the pair at one core's NAPI refill rate (~3.8 Mpps).
if os.environ.get("BENCH_E3_ONVM_TX_CPU"):
    LAYOUT["onvm"]["tx"] = tuple(int(os.environ["BENCH_E3_ONVM_TX_CPU"]) if c == 22 else c
                                 for c in LAYOUT["onvm"]["tx"])
# role tuples: tx, rx, ingress, path id, hops env, default hops
CHAINS = {
    "native": ("GEN_AF_XDP", "GEN_AF_XDP", "DUT_AF_XDP", 3, "BENCH_NATIVE_NFS", 2),
    "onvm": ("GEN_DPDK", "GEN_DPDK", "DUT_DPDK", 7, "BENCH_ONVM_NFS", 2),
}
SOCKET_MEM_MB = 1536
# The master lcores (6, 13) are not on the generator NUMA node. DPDK reserves
# per-process structures on the master's socket (rte_eth_dev_shared_data_prepare
# calls rte_memzone_reserve(..., rte_socket_id(), ...)), and those nodes have no
# hugepages by default, so without memory there EAL probing panics with
# "Cannot allocate ethdev shared data" (qualification point q5-concurrent).
MASTER_SOCKET_MEM_MB = 64


def active_chains(value: str | None) -> list[str]:
    value = value or "both"
    if value == "both":
        return ["native", "onvm"]
    if value in CHAINS:
        return [value]
    raise ValueError("BENCH_CONCURRENT_ACTIVE must be native, onvm or both")


def cores(text_set) -> str:
    return ",".join(str(c) for c in sorted(text_set))


def layout_cores(chain: str) -> set[int]:
    layout = LAYOUT[chain]
    return set(layout["tx"]) | set(layout["rx"]) | {layout["master"]}


def check_layout(gen_cpus: set[int]) -> None:
    native, onvm = layout_cores("native"), layout_cores("onvm")
    if native & onvm:
        raise RuntimeError("concurrent generator layouts overlap")
    if not (native | onvm) <= gen_cpus:
        raise RuntimeError("concurrent generator cores lie outside GEN_BENCH_CPUS")


def socket_mem(chain: str, gen_numa: int, cpu_nodes: dict[int, int]) -> list[int]:
    """Per-NUMA-node --socket-mem (MB) for one chain: the packet memory on the
    generator node plus a small reservation on the master lcore's node."""
    master_node = cpu_nodes[LAYOUT[chain]["master"]]
    memory = [0] * (max(max(cpu_nodes.values()), gen_numa) + 1)
    memory[gen_numa] += SOCKET_MEM_MB
    if master_node != gen_numa:
        memory[master_node] += MASTER_SOCKET_MEM_MB
    return memory


def hugepages_needed(chains: list[str], gen_numa: int, cpu_nodes: dict[int, int]) -> dict[int, int]:
    """2 MB pages per node for the active generators (256 spare on the generator node)."""
    pages = {gen_numa: 256}
    for chain in chains:
        for node, mb in enumerate(socket_mem(chain, gen_numa, cpu_nodes)):
            if mb:
                pages[node] = pages.get(node, 0) + mb // 2
    return pages


def generator_command(chain: str, config: dict, macs: dict, binary: str, output: Path,
                      huge_dir: str, prefix: str, duration: int, warmup: int,
                      frame_size: int, rate: int, hops: int, flows: int,
                      memory: list[int]) -> list[str]:
    """Exact capacitygen argv for one chain (pure; unit-tested)."""
    tx, rx, ingress, path, _, _ = CHAINS[chain]
    layout = LAYOUT[chain]
    lcores = layout_cores(chain)
    return ["taskset", "-c", cores(lcores), binary,
            "-l", cores(lcores), "-n", "4", "--master-lcore", str(layout["master"]),
            "-w", config[tx + "_PCI"],
            "--socket-mem=" + ",".join(map(str, memory)), "--huge-dir", huge_dir,
            "--file-prefix", prefix, "--",
            "--tx-device", config[tx + "_PCI"], "--rx-device", config[rx + "_PCI"],
            "--source", macs[rx], "--destination", macs[ingress],
            "--final-source", macs[ingress], "--output", str(output),
            "--duration", str(duration), "--warmup", str(warmup),
            "--frame-size", str(frame_size), "--rate-pps", str(rate),
            "--path", str(path), "--final-path", str(path), "--hops", str(hops),
            "--queues", str(layout["queues"]), "--flows", str(flows),
            "--tx-cores", ",".join(map(str, layout["tx"])),
            "--rx-cores", ",".join(map(str, layout["rx"]))]


def chain_audit(records: list[dict], chain: str, delivered_all: int, nfs: int) -> list[str]:
    """NF stage identities and coverage of delivered controlled frames."""
    key = "native_nf" if chain == "native" else "onvm_nf"
    expected = set(range(nfs)) if chain == "native" else set(range(1, nfs + 1))
    stages = {}
    for record in records:
        if key in record and (record[key] not in stages or
                              record.get("rx_packets", 0) >= stages[record[key]].get("rx_packets", 0)):
            stages[record[key]] = record
    errors = []
    if set(stages) != expected:
        errors.append(f"{chain}: NF stage identities {sorted(stages)} != {sorted(expected)}")
    for index, record in stages.items():
        if record.get("rx_packets", -1) < delivered_all or record.get("tx_packets", -1) < delivered_all:
            errors.append(f"{chain}: NF {index} counters do not cover delivered packets")
        if chain == "native" and record.get("benchmark_hop_failures") != 0:
            errors.append(f"{chain}: NF {index} benchmark hop failures")
    return errors


def manager_audit(records: list[dict], ownership_fields) -> list[str]:
    errors = []
    # Pass-rule readback lines also carry "port"; only socket stats count.
    sockets = [r for r in records if "port" in r and not r.get("xdp_pass_rules")]
    if {r["port"] for r in sockets} != {"port0", "port1"}:
        errors.append("both manager ports must report socket records")
    for record in sockets:
        if record.get("zero_copy") is not True:
            errors.append(f"socket {record.get('port')}: zero-copy inactive")
        for field in ownership_fields:
            if record.get(field) != 0:
                errors.append(f"socket {record.get('port')}: {field}")
    if any(r.get("crosschain_ready") for r in records):
        errors.append("independent chains must not create the cross-chain IPC")
    frames = [r for r in records if r.get("frame_audit")]
    if not frames:
        errors.append("shutdown frame conservation record absent")
    for record in frames:
        if any(record.get(k) != 0 for k in ("unaccounted", "overcounted", "tx_inflight")):
            errors.append("shutdown frame conservation failed")
    return errors


def summarize(result: dict, samples: list[float], duration: float, rate: int,
              frame_size: int, percentile) -> dict:
    offered, received = result["offered_packets"], result["received_packets"]
    actual = offered / result["duration_seconds"]
    return {
        "requested_pps": rate, "offered_packets": offered, "received_packets": received,
        "loss_pct": (offered - received) * 100 / offered if offered else None,
        "offered_mpps": actual / 1e6, "rx_mpps": received / result["duration_seconds"] / 1e6,
        "rx_wire_gbps": received / result["duration_seconds"] * (frame_size + 20) * 8 / 1e9,
        "generator_rate_error_pct": abs(actual - rate) * 100 / rate,
        "out_of_order_packets": result["out_of_order_packets"],
        "latency_samples": len(samples),
        **{f"latency_{name}_us": percentile(samples, q)
           for name, q in (("p50", .5), ("p95", .95), ("p99", .99), ("p999", .999))},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--duration", type=int, required=True)
    parser.add_argument("--frame-size", type=int, required=True)
    parser.add_argument("--rate-pps", type=int, default=None,
                        help="native generator rate (default: run.sh's rate)")
    parser.add_argument("--stop-pid", type=int, action="append", required=True)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("hardware point measurement requires root")
    import measure_point as mp
    from metadata import parse_env
    from collect import cpu_snapshot, softirq_snapshot, cpu_deltas, softirq_delta, parse_cpu_set
    sys.path.insert(0, str(ROOT / "bench/capacity"))
    import capacity_support

    output = args.output.resolve()
    if (ROOT / "bench/results").resolve() not in output.parents:
        parser.error("output must be under repository benchmark results")
    if not 1 <= args.duration <= 300 or not 64 <= args.frame_size <= 1518:
        parser.error("invalid point settings")
    if os.environ.get("BENCH_CAPACITY_MODE") != "1":
        parser.error("concurrent points run in capacity mode (BENCH_CAPACITY_MODE=1)")
    os.sched_setaffinity(0, {0})
    chains = active_chains(os.environ.get("BENCH_CONCURRENT_ACTIVE"))
    native_rate = args.rate_pps or int(os.environ["BENCH_CONCURRENT_NATIVE_PPS"])
    rates = {"native": native_rate,
             "onvm": int(os.environ.get("BENCH_CONCURRENT_ONVM_PPS", native_rate))}
    line = math.floor(1e11 / ((args.frame_size + 20) * 8))
    if any(not 0 < rates[c] <= line for c in chains):
        parser.error("per-chain rate outside (0, line rate]")

    metadata_path = output / "metadata.json"
    metadata = json.loads(metadata_path.read_text())
    if metadata["variant"] != "independent_concurrent":
        parser.error("concurrent controller only measures independent_concurrent")
    config = parse_env(Path(os.environ.get("BENCH_CONFIG", ROOT / "bench/config/amma.env")))
    dut_cpus, gen_cpus = parse_cpu_set(config["DUT_BENCH_CPUS"]), parse_cpu_set(config["GEN_BENCH_CPUS"])
    check_layout(gen_cpus)
    registry = {}
    for row in (output / "raw/state/pids.tsv").read_text().splitlines():
        pid, start, *_ = row.split("\t")
        registry[pid] = start
    for pid in args.stop_pid:
        observed = mp.proc_stat(pid)
        if observed is None or registry.get(str(pid)) != observed["start"]:
            raise RuntimeError(f"unowned or stale DUT PID {pid}")
    processes = mp.descendants(args.stop_pid)
    dut_affinity = mp.constrain_threads(processes, dut_cpus)
    raw = output / "raw"
    with (raw / "state/pids.tsv").open("a") as stream:
        for pid in processes:
            observed = mp.proc_stat(pid)
            registry[str(pid)] = observed["start"]
            stream.write(f"{pid}\t{observed['start']}\tpaper-dut-component\n")
    mp.command(["bash", ROOT / "bench/common/hugepages.sh", "prepare", raw / "state"])
    gen_numa = int(config["GEN_NUMA"])
    cpu_nodes = {cpu: int(path.parent.name[4:])
                 for path in Path("/sys/devices/system/node").glob("node[0-9]*/cpulist")
                 for cpu in parse_cpu_set(path.read_text().strip())}
    # Node changes are undone by cleanup.sh from run.sh's hugepage snapshot.
    for node, pages in sorted(hugepages_needed(chains, gen_numa, cpu_nodes).items()):
        node_hp = Path(f"/sys/devices/system/node/node{node}/hugepages/hugepages-2048kB")
        if int((node_hp / "nr_hugepages").read_text()) < pages:
            (node_hp / "nr_hugepages").write_text(f"{pages}\n")
        if int((node_hp / "free_hugepages").read_text()) < pages:
            raise RuntimeError(f"generator hugepages unavailable on NUMA node {node}")
    capacity_support.prepare(output, config, "independent_concurrent")
    binary = os.environ.get("BENCH_CAPACITY_GENERATOR",
                            str(ROOT / "bench/generator/capacitygen/build/bench_capacitygen"))
    macs = {role: Path(f"/sys/class/net/{config[role]}/address").read_text().strip()
            for role in ("GEN_AF_XDP", "GEN_DPDK", "DUT_AF_XDP", "DUT_DPDK")}
    warmup = int(os.environ.get("BENCH_POINT_WARMUP_SECONDS", "5"))
    flows = int(config.get("BENCH_GEN_FLOWS", "56"))
    commands, generators, logs = {}, {}, []
    for chain in chains:
        directory = output / f"generator-{chain}"
        directory.mkdir()
        hops = int(os.environ.get(CHAINS[chain][4], CHAINS[chain][5]))
        commands[chain] = generator_command(
            chain, config, macs, binary, directory, str(raw / "state/hugetlbfs"),
            f"p5_conc_{chain}_{os.getpid()}", args.duration, warmup, args.frame_size,
            rates[chain], hops, flows, socket_mem(chain, gen_numa, cpu_nodes))
    metadata.update(generator_type="two-concurrent-sequenced-capacitygen", active_chains=chains,
                    per_chain_requested_pps={c: rates[c] for c in chains},
                    generator_commands=commands, warmup_seconds=warmup,
                    duration_seconds=args.duration, capacity_claim=False,
                    generator_binary_sha256=hashlib.sha256(Path(binary).read_bytes()).hexdigest(),
                    run=int(os.environ.get("BENCH_PAPER_REPETITION", "1")))
    mp.save(metadata_path, metadata)
    roles = ("DUT_AF_XDP", "DUT_DPDK", "GEN_AF_XDP", "GEN_DPDK")
    mp.command(["ip", "route", "show", "default"], stdout=(raw / "paper-route-before.txt").open("w"))
    errors = []
    try:
        for chain in chains:
            log = (raw / f"capacitygen-{chain}.log").open("w")
            logs.append(log)
            generators[chain] = subprocess.Popen(commands[chain], stdout=log, stderr=subprocess.STDOUT)
            with (raw / "state/pids.tsv").open("a") as stream:
                stream.write(f"{generators[chain].pid}\t{mp.proc_stat(generators[chain].pid)['start']}"
                             f"\tpaper-generator-{chain}\n")
        deadline = time.monotonic() + warmup + 30
        while not all((output / f"generator-{c}/ready").exists() for c in chains):
            if any(g.poll() is not None for g in generators.values()) or time.monotonic() > deadline:
                raise RuntimeError("a concurrent generator did not become ready")
            time.sleep(0.01)
        generator_affinity = {c: mp.constrain_threads(mp.descendants([g.pid]), gen_cpus)
                              for c, g in generators.items()}
        capacity_support.verify_no_pause(raw / "state")
        mp.command(["bash", ROOT / "bench/common/counters.sh", "--output", raw / "paper-nic-measurement-before.json",
                    "--interfaces", *[config[r] for r in roles]],
                   stdout=(raw / "paper-nic-measurement-before.log").open("w"))
        mp.save(raw / "paper-thread-affinity.json", {"dut": dut_affinity, "generators": generator_affinity})
        before_cpu, before_softirq, started = cpu_snapshot(), softirq_snapshot(), time.monotonic_ns()
        for chain in chains:   # back-to-back: both measured intervals start within ~1 ms
            (output / f"generator-{chain}/start").touch()
        deadline = time.monotonic() + args.duration + 10
        while not all((output / f"generator-{c}/measurement-complete").exists() for c in chains):
            if any(g.poll() is not None for g in generators.values()) or time.monotonic() > deadline:
                raise RuntimeError("a concurrent generator did not complete its measurement")
            for pid in args.stop_pid:
                state = mp.proc_stat(pid)
                if state is None or state["state"] == "Z":
                    raise RuntimeError(f"DUT PID {pid} exited during measurement")
            time.sleep(0.002)
        after_cpu, after_softirq, ended = cpu_snapshot(), softirq_snapshot(), time.monotonic_ns()
        for chain, generator in generators.items():
            if generator.wait(timeout=15) != 0:
                raise RuntimeError(f"{chain} generator failed")
        for pid in args.stop_pid:
            mp.stop_owned(pid, registry)
        mp.command(["bash", ROOT / "bench/common/counters.sh", "--output", raw / "paper-nic-after.json",
                    "--interfaces", *[config[r] for r in roles]], stdout=(raw / "paper-nic-after.log").open("w"))
        records = []
        for text in (raw / "manager.log").read_text(errors="replace").splitlines():
            try:
                entry = json.loads(text)
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict):
                records.append(entry)
        errors += manager_audit(records, mp.OWNERSHIP_ERRORS)
        per_chain = {}
        for chain in chains:
            directory = output / f"generator-{chain}"
            result = json.loads((directory / "result.json").read_text())
            samples = sorted(float(v) for v in (directory / "latency-us.txt").read_text().splitlines())
            chain_errors = [e for e in mp.generator_errors(result, args.duration, samples)
                            if e != "out_of_order_packets"]
            chain_errors += capacity_support.audit_flows(directory, result, mp.audit_sequence_bitmap, samples)
            delivered_all = result["received_packets"] + result["warmup_received_packets"]
            nfs = int(os.environ.get(CHAINS[chain][4], CHAINS[chain][5]))
            chain_errors += chain_audit(records, chain, delivered_all, nfs)
            per_chain[chain] = dict(summarize(result, samples, args.duration, rates[chain],
                                              args.frame_size, mp.percentile),
                                    errors=sorted(set(chain_errors)))
            errors += [f"{chain}: {e}" for e in chain_errors if not e.startswith(chain)]
            errors += [e for e in chain_errors if e.startswith(chain)]
        mp.command(["ip", "route", "show", "default"], stdout=(raw / "paper-route-after.txt").open("w"))
        if (raw / "paper-route-before.txt").read_text() != (raw / "paper-route-after.txt").read_text():
            errors.append("management route changed")
        cpu_seconds = (ended - started) / 1e9
        cpu = cpu_deltas(before_cpu, after_cpu, dut_cpus, cpu_seconds)
        mp.save(raw / "paper-efficiency.json", {"cpu": cpu, "network_softirqs":
                softirq_delta(before_softirq, after_softirq, dut_cpus), "window_seconds": cpu_seconds})
        point = {"schema_version": 1, "benchmark": metadata["benchmark"], "variant": "independent_concurrent",
                 "frame_size": args.frame_size, "duration_seconds": args.duration,
                 "active_chains": chains, "chains": per_chain,
                 # Aggregate fields keep run_point/report tooling working.
                 "offered_packets": sum(c["offered_packets"] for c in per_chain.values()),
                 "received_packets": sum(c["received_packets"] for c in per_chain.values()),
                 "generator_rate_pass": all(c["generator_rate_error_pct"] <= 1 for c in per_chain.values()),
                 "active_core_equivalents": cpu["active_core_equivalents"],
                 "correctness_pass": not errors, "errors": sorted(set(errors))}
        offered = point["offered_packets"]
        point["loss_pct"] = (offered - point["received_packets"]) * 100 / offered if offered else None
        mp.save(output / "measurement-summary.json", point)
        print(json.dumps(point, sort_keys=True))
        return 0 if not errors else 1
    finally:
        for generator in generators.values():
            if generator.poll() is None:
                generator.send_signal(2)
                try:
                    generator.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    generator.terminate()
                    generator.wait(timeout=10)
        for log in logs:
            log.close()


if __name__ == "__main__":
    raise SystemExit(main())
