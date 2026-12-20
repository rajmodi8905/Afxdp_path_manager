#!/usr/bin/env python3
"""Collect a best-effort, dependency-free benchmark metadata snapshot."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import platform
import re
import shutil
import subprocess
from typing import Any


ROOT = pathlib.Path(__file__).resolve().parents[2]


def command(*args: str) -> dict[str, Any]:
    binary = shutil.which(args[0])
    if binary is None:
        return {"command": list(args), "available": False, "returncode": None,
                "stdout": "", "stderr": "command not found"}
    proc = subprocess.run(
        [binary, *args[1:]], cwd=ROOT, text=True, capture_output=True,
        check=False,
    )
    return {"command": list(args), "available": True,
            "returncode": proc.returncode, "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip()}


def scalar(*args: str) -> str | None:
    result = command(*args)
    return result["stdout"] if result["returncode"] == 0 else None


def read_text(path: pathlib.Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return None


def load_json(path: pathlib.Path | None) -> Any:
    if path is None:
        return None
    try:
        with path.open(encoding="utf-8") as stream:
            return json.load(stream)
    except (OSError, json.JSONDecodeError):
        return None


def parse_env(path: pathlib.Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("'\"")
    return values


def git_metadata() -> dict[str, Any]:
    status = scalar("git", "status", "--porcelain", "--untracked-files=normal")
    submodules = scalar("git", "submodule", "status", "--recursive")
    return {
        "sha": scalar("git", "rev-parse", "HEAD"),
        "branch": scalar("git", "branch", "--show-current"),
        "dirty": bool(status),
        "status": status or "",
        "submodules": submodules or "",
    }


def cpu_metadata() -> dict[str, Any]:
    lscpu = command("lscpu", "--json")
    parsed: Any = None
    if lscpu["returncode"] == 0:
        try:
            parsed = json.loads(lscpu["stdout"])
        except json.JSONDecodeError:
            parsed = None
    return {
        "model": scalar("bash", "-c", "lscpu | sed -n 's/^Model name:[[:space:]]*//p'"),
        "topology": parsed,
        "online": read_text(pathlib.Path("/sys/devices/system/cpu/online")),
        "smt_active": read_text(pathlib.Path("/sys/devices/system/cpu/smt/active")),
        "governors": sorted(set(filter(None, (
            read_text(path) for path in pathlib.Path(
                "/sys/devices/system/cpu/cpufreq").glob(
                    "policy*/scaling_governor")
        )))),
    }


def irq_metadata(name: str) -> list[dict[str, str | None]]:
    device = pathlib.Path("/sys/class/net") / name / "device"
    irq_dir = device / "msi_irqs"
    interrupts = (read_text(pathlib.Path("/proc/interrupts")) or "").splitlines()
    rows: list[dict[str, str | None]] = []
    for irq_path in sorted(irq_dir.glob("[0-9]*"), key=lambda p: int(p.name)):
        irq = irq_path.name
        line = next((entry for entry in interrupts
                     if re.match(rf"\s*{re.escape(irq)}:", entry)), None)
        rows.append({
            "irq": irq,
            "smp_affinity_list": read_text(pathlib.Path(
                f"/proc/irq/{irq}/smp_affinity_list")),
            "interrupts_line": line.strip() if line else None,
        })
    return rows


def interface_metadata(name: str, expected_pci: str | None) -> dict[str, Any]:
    base = pathlib.Path("/sys/class/net") / name
    exists = base.exists()
    device = base / "device"
    pci = None
    if device.exists():
        try:
            pci = device.resolve().name
        except OSError:
            pass
    driver = None
    driver_link = device / "driver"
    if driver_link.exists():
        try:
            driver = driver_link.resolve().name
        except OSError:
            pass
    return {
        "name": name,
        "exists": exists,
        "expected_pci": expected_pci,
        "pci": pci,
        "pci_matches": bool(pci and expected_pci and pci.lower() == expected_pci.lower()),
        "numa_node": read_text(device / "numa_node"),
        "operstate": read_text(base / "operstate"),
        "mtu": read_text(base / "mtu"),
        "driver": driver,
        "address": read_text(base / "address"),
        "link": command("ip", "-details", "link", "show", "dev", name),
        "ethtool": command("ethtool", name),
        "channels": command("ethtool", "-l", name),
        "coalescing": command("ethtool", "-c", name),
        "ring_parameters": command("ethtool", "-g", name),
        "features": command("ethtool", "-k", name),
        "firmware": command("ethtool", "-i", name),
        "fec": command("ethtool", "--show-fec", name),
        "statistics": command("ethtool", "-S", name),
        "irq_affinity": irq_metadata(name),
    }


def hugepage_metadata() -> dict[str, Any]:
    nodes: dict[str, Any] = {}
    for path in sorted(pathlib.Path("/sys/devices/system/node").glob(
            "node*/hugepages/hugepages-*")):
        nodes[str(path)] = {
            "nr_hugepages": read_text(path / "nr_hugepages"),
            "free_hugepages": read_text(path / "free_hugepages"),
            "surplus_hugepages": read_text(path / "surplus_hugepages"),
        }
    return {"nodes": nodes, "mounts": scalar("findmnt", "-J", "-t", "hugetlbfs")}


def version_metadata() -> dict[str, Any]:
    dpdk_dir = ROOT / "dpdk"
    dpdk_git = ("git", "-C", str(dpdk_dir))
    toplevel = scalar(*dpdk_git, "rev-parse", "--show-toplevel")
    # Git searches parent directories. An empty submodule directory would
    # otherwise report the harness revision as the DPDK revision.
    initialized = toplevel is not None and pathlib.Path(toplevel).resolve() == dpdk_dir.resolve()
    dpdk_status = scalar(*dpdk_git, "status", "--porcelain") if initialized else None
    gitlink = scalar("git", "ls-files", "--stage", "--", "dpdk") or ""
    gitlink_fields = gitlink.split()
    return {
        "kernel": platform.release(),
        "os": scalar("bash", "-c", ". /etc/os-release && printf '%s' \"$PRETTY_NAME\""),
        "dpdk_version": read_text(dpdk_dir / "VERSION"),
        "dpdk_sha": scalar(*dpdk_git, "rev-parse", "HEAD") if initialized else None,
        "dpdk_dirty": bool(dpdk_status) if dpdk_status is not None else None,
        "dpdk_gitlink": gitlink_fields[1] if len(gitlink_fields) == 4 and gitlink_fields[0] == "160000" else None,
        "python": platform.python_version(),
        "perf": scalar("perf", "--version"),
    }


def stale_processes() -> list[dict[str, Any]]:
    names = {
        "onvm_mgr", "onvm_mgr_afxdp", "onvm_mgr_combined", "testpmd",
        "l2fwd", "pktgen", "MoonGen", "moongen",
    }
    found: list[dict[str, Any]] = []
    for proc_dir in pathlib.Path("/proc").glob("[0-9]*"):
        comm = read_text(proc_dir / "comm")
        if comm not in names:
            continue
        found.append({
            "pid": int(proc_dir.name),
            "comm": comm,
            "cmdline": (read_text(proc_dir / "cmdline") or "").replace("\0", " "),
        })
    return sorted(found, key=lambda item: item["pid"])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=pathlib.Path, required=True)
    parser.add_argument("--config", type=pathlib.Path,
                        default=pathlib.Path(os.environ.get(
                            "BENCH_CONFIG", str(ROOT / "bench/config/amma.env"))))
    parser.add_argument("--checks", type=pathlib.Path)
    parser.add_argument("--benchmark", default=os.environ.get("BENCHMARK", "preflight"))
    parser.add_argument("--variant", default=os.environ.get("VARIANT", "metadata-only"))
    parser.add_argument("--frame-size", type=int)
    parser.add_argument("--run", type=int)
    args = parser.parse_args()
    config = parse_env(args.config)
    interfaces = {
        key: interface_metadata(config[key], config.get(f"{key}_PCI"))
        for key in ("DUT_AF_XDP", "DUT_DPDK", "GEN_AF_XDP", "GEN_DPDK")
        if key in config
    }
    payload = {
        "schema_version": 1,
        "captured_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "benchmark": args.benchmark,
        "variant": args.variant,
        "frame_size": args.frame_size,
        "run": args.run,
        "build_mode": os.environ.get("BENCH_BUILD_MODE", config.get("BENCH_BUILD_MODE")),
        "generator_type": os.environ.get("BENCH_GENERATOR", "not-started"),
        "duration_seconds": os.environ.get("BENCH_DURATION_SECONDS", config.get("BENCH_DURATION_SECONDS")),
        "warmup_seconds": os.environ.get("BENCH_WARMUP_SECONDS", config.get("BENCH_WARMUP_SECONDS")),
        "queue_count": os.environ.get("BENCH_QUEUE_COUNT", config.get("BENCH_QUEUE_COUNT")),
        "chain_length": os.environ.get("BENCH_CHAIN_LENGTH"),
        "polling_mode": os.environ.get("BENCH_POLLING_MODE", "unspecified"),
        "core_allocation": {
            "dut": os.environ.get("DUT_BENCH_CPUS", config.get("DUT_BENCH_CPUS")),
            "generator": os.environ.get("GEN_BENCH_CPUS", config.get("GEN_BENCH_CPUS")),
        },
        "git": git_metadata(),
        "versions": version_metadata(),
        "cpu": cpu_metadata(),
        "numa": command("numactl", "--hardware"),
        "hugepages": hugepage_metadata(),
        "interfaces": interfaces,
        "stale_processes": stale_processes(),
        "preflight_checks": load_json(args.checks),
        "configuration": config,
        "environment_overrides": {
            key: value for key, value in sorted(os.environ.items())
            if key.startswith("BENCH_")
        },
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n",
                           encoding="utf-8")
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
