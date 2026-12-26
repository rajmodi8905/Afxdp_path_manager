#!/usr/bin/env python3
"""E4 fair kernel-only baseline: the XPM generator at a trivial rate (ROOT STEP).

Every manager point of E4 runs capacitygen (bench/paper/measure_point.py) on
the generator port whose macvlan child carries the TCP client, with the
capacity host preparation (PAUSE off on all four ports, irqbalance paused,
queue-0 IRQs on BENCH_PAIRED_IRQ_CPU, other IRQs off the bench CPUs). The
kernel-only TCP condition used to run with none of that, so it was not
comparable. This runs the same generator command (same ports, promiscuous
mode, queues, flows, frame size) at --rate-pps (1000) under the same
capacity_support preparation, with no DUT manager and no XDP program, for as
long as the sequencer's iperf3 test needs. Frames reach the DUT kernel stack,
which drops the unknown ethertype; the generator's own loss verdict is
irrelevant and only recorded.

  baseline_generator.py --output POINT_DIR --variant V --frame-size B --rate-pps R --duration S

Writes POINT_DIR/generator/{ready,start} like a measured point (the sequencer
waits for generator/start) and POINT_DIR/raw/baseline-generator.json. Host
state (hugepages, capacity preparation) is restored and read back on every
exit path. Exit status 0 ok, 2 generator failure with the host restored,
1 restoration failure (the sequencer stops the campaign).
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
for sub in ("bench/paper", "bench/common", "bench/capacity", "bench/efficiency"):
    sys.path.insert(0, str(ROOT / sub))


def generator_argv(config, variant, binary, frame_size, rate_pps, duration, warmup,
                   generator_dir, huge_dir, file_prefix, mode_arguments):
    """capacitygen command of a capacity-mode measure_point.py run (pure).

    Mirrors measure_point.py's capacity argv; mode_arguments is
    measure_point.generator_mode_arguments(...) (E4: --promiscuous rx).
    """
    from measure_point import VARIANTS
    tx_role, rx_role, ingress_role, path_id, final_path, hops = VARIANTS[variant]
    if variant in ("zero_copy_ipc_o2a", "zero_copy_ipc_a2o"):
        hops = int(os.environ.get("BENCH_NATIVE_NFS", "2")) + int(os.environ.get("BENCH_ONVM_NFS", "2"))
    mac = lambda role: Path(f"/sys/class/net/{config[role]}/address").read_text().strip()
    argv = ["taskset", "-c", config["GEN_BENCH_CPUS"], str(binary),
            "-l", config["GEN_BENCH_CPUS"], "-n", "4", "--master-lcore", config.get("BENCH_GEN_MASTER_CORE", "23")]
    for role in dict.fromkeys((tx_role, rx_role)):
        argv += ["-w", config[role + "_PCI"]]
    argv += ["--socket-mem=0,0,4096,0", "--huge-dir", str(huge_dir), "--file-prefix", file_prefix, "--",
             "--tx-device", config[tx_role + "_PCI"], "--rx-device", config[rx_role + "_PCI"],
             "--source", mac(rx_role), "--destination", mac(ingress_role),
             "--final-source", mac(ingress_role), "--output", str(generator_dir),
             "--duration", str(duration), "--warmup", str(warmup),
             "--frame-size", str(frame_size), "--rate-pps", str(rate_pps),
             "--path", str(path_id), "--final-path", str(final_path), "--hops", str(hops),
             "--queues", config["BENCH_GEN_QUEUES"], "--flows", config["BENCH_GEN_FLOWS"]]
    return argv + list(mode_arguments)


def hugepages(action, state):
    subprocess.run(["bash", str(ROOT / "bench/common/hugepages.sh"), action, str(state)], check=True)


def hugepages_restored(state):
    errors = []
    for line in (state / "hugepages.tsv").read_text().splitlines():
        path, expected = line.split("\t")
        if Path(path).read_text().strip() != expected:
            errors.append(path)
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--variant", required=True)
    parser.add_argument("--frame-size", type=int, required=True)
    parser.add_argument("--rate-pps", type=int, required=True)
    parser.add_argument("--duration", type=int, required=True)
    parser.add_argument("--warmup", type=int, default=int(os.environ.get("BENCH_POINT_WARMUP_SECONDS", "5")))
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("baseline_generator.py is a root step")
    from metadata import parse_env
    from measure_point import generator_mode_arguments
    import capacity_support
    config = parse_env(Path(os.environ.get("BENCH_CONFIG", ROOT / "bench/config/amma.env")))
    output = args.output.resolve()
    raw, generator_dir = output / "raw", output / "generator"
    state = raw / "state"
    state.mkdir(parents=True, exist_ok=False)
    generator_dir.mkdir()
    binary = Path(os.environ.get("BENCH_CAPACITY_GENERATOR", ROOT / "bench/generator/capacitygen/build/bench_capacitygen"))
    record = {"purpose": "E4 kernel-only baseline: generator-port state shared with the XPM points",
              "rate_pps": args.rate_pps, "frame_size": args.frame_size, "variant": args.variant,
              "duration_s": args.duration, "dut_manager": None, "xdp_program": None}
    generator, errors, restore_errors = None, [], []
    try:
        hugepages("snapshot", state)
        hugepages("prepare", state)
        gen_hp = Path(f"/sys/devices/system/node/node{config['GEN_NUMA']}/hugepages/hugepages-2048kB")
        if int((gen_hp / "nr_hugepages").read_text()) < 2048:
            (gen_hp / "nr_hugepages").write_text("2048\n")
        if int((gen_hp / "free_hugepages").read_text()) < 2048:
            raise RuntimeError("generator-local hugepages unavailable")
        capacity_support.prepare(output, config, args.variant)
        argv = generator_argv(config, args.variant, binary, args.frame_size, args.rate_pps, args.duration,
                              args.warmup, generator_dir, state / "hugetlbfs", f"p5_baseline_gen_{os.getpid()}",
                              generator_mode_arguments(os.environ, args.variant, raw, args.frame_size))
        record["generator_command"] = argv
        with (raw / "pointgen.log").open("w") as log:
            generator = subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + args.warmup + 60
        while not (generator_dir / "ready").exists():
            if generator.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError("baseline generator did not become ready")
            time.sleep(0.05)
        capacity_support.verify_no_pause(state)
        (generator_dir / "start").touch()
        record["start_wall"] = time.time()
        record["generator_returncode"] = generator.wait(timeout=args.duration + 60)
        record["measurement_complete"] = (generator_dir / "measurement-complete").exists()
    except Exception as error:
        errors.append(f"generator: {error}")
    finally:
        if generator is not None and generator.poll() is None:
            generator.send_signal(signal.SIGINT)
            try:
                generator.wait(timeout=20)
            except subprocess.TimeoutExpired:
                generator.kill()
                generator.wait(timeout=10)
        try:
            capacity_support.restore(state)
        except Exception as error:
            restore_errors.append(f"capacity restore: {error}")
        try:
            hugepages("restore", state)
            restore_errors += [f"hugepages not restored: {p}" for p in hugepages_restored(state)]
        except Exception as error:
            restore_errors.append(f"hugepages restore: {error}")
        record.update(errors=errors, restore_errors=restore_errors)
        (raw / "baseline-generator.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    if errors or restore_errors:
        print("baseline generator: " + "; ".join(errors + restore_errors), file=sys.stderr)
    # 1: host state not restored (the campaign must stop); 2: generator failed, host restored.
    return 1 if restore_errors else 2 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
