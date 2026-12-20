#!/usr/bin/env python3
"""Collect pinned userspace and kernel-networking CPU attribution."""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path
from typing import Any


def parse_cpu_set(value: str) -> set[int]:
    cpus: set[int] = set()
    for item in value.split(","):
        bounds = item.split("-", 1)
        try:
            start = int(bounds[0])
            end = int(bounds[-1])
        except ValueError as error:
            raise ValueError(f"invalid CPU set: {value}") from error
        if start < 0 or end < start:
            raise ValueError(f"invalid CPU set: {value}")
        cpus.update(range(start, end + 1))
    if not cpus:
        raise ValueError("CPU set is empty")
    return cpus


def cpu_spec(value: str, fields: int) -> tuple[str, ...]:
    parts = value.split(":", fields - 1)
    if len(parts) != fields or any(not part for part in parts):
        raise ValueError(f"invalid component specification: {value}")
    return tuple(parts)


def task_snapshot(pid: int) -> dict[int, dict[str, Any]]:
    result: dict[int, dict[str, Any]] = {}
    for task in (Path("/proc") / str(pid) / "task").glob("[0-9]*"):
        try:
            tid = int(task.name)
            stat = (task / "stat").read_text(encoding="utf-8")
            closing = stat.rfind(")")
            fields = stat[closing + 2:].split()
            result[tid] = {
                "comm": stat[stat.find("(") + 1:closing],
                "cpu": int(fields[36]),
                "runtime_ns": int((task / "schedstat").read_text(
                    encoding="utf-8").split()[0]),
            }
        except (OSError, ValueError, IndexError):
            continue
    return result


def cpu_snapshot() -> dict[int, tuple[int, ...]]:
    result: dict[int, tuple[int, ...]] = {}
    for raw in Path("/proc/stat").read_text(encoding="utf-8").splitlines():
        fields = raw.split()
        if not fields or not fields[0].startswith("cpu") or not fields[0][3:].isdigit():
            continue
        values = tuple(int(value) for value in fields[1:9])
        result[int(fields[0][3:])] = values
    return result


def softirq_snapshot() -> dict[str, dict[int, int]]:
    lines = Path("/proc/softirqs").read_text(encoding="utf-8").splitlines()
    cpus = [int(item[3:]) for item in lines[0].split() if item.startswith("CPU")]
    result: dict[str, dict[int, int]] = {}
    for raw in lines[1:]:
        if ":" not in raw:
            continue
        name, values = raw.split(":", 1)
        counts = values.split()
        if len(counts) == len(cpus):
            result[name.strip()] = {
                cpu: int(value) for cpu, value in zip(cpus, counts)
            }
    return result


def task_delta(before: dict[int, dict[str, Any]],
               after: dict[int, dict[str, Any]], cpus: set[int]) -> int:
    total = 0
    for tid in before.keys() & after.keys():
        if before[tid]["cpu"] in cpus or after[tid]["cpu"] in cpus:
            total += max(0, after[tid]["runtime_ns"] - before[tid]["runtime_ns"])
    return total


def cpu_deltas(before: dict[int, tuple[int, ...]],
               after: dict[int, tuple[int, ...]], cpus: set[int],
               duration: float) -> dict[str, float]:
    ticks = {"total": 0, "busy": 0, "system": 0, "irq": 0, "softirq": 0}
    for cpu in cpus:
        old, new = before[cpu], after[cpu]
        delta = [max(0, right - left) for left, right in zip(old, new)]
        ticks["total"] += sum(delta)
        ticks["busy"] += sum(delta) - delta[3] - delta[4]
        ticks["system"] += delta[2]
        ticks["irq"] += delta[5]
        ticks["softirq"] += delta[6]
    tick_ns = 1_000_000_000 / os.sysconf("SC_CLK_TCK")
    return {
        **{f"{key}_ticks": value for key, value in ticks.items()},
        "kernel_cpu_time_ns": (ticks["system"] + ticks["irq"] +
                               ticks["softirq"]) * tick_ns,
        "active_core_equivalents": ticks["busy"] * tick_ns /
                                   (duration * 1_000_000_000),
    }


def softirq_delta(before: dict[str, dict[int, int]],
                  after: dict[str, dict[int, int]], cpus: set[int]) -> dict[str, int]:
    return {name: sum(max(0, after.get(name, {}).get(cpu, 0) -
                             before.get(name, {}).get(cpu, 0)) for cpu in cpus)
            for name in ("NET_RX", "NET_TX")}


def has_evidence(component: dict[str, Any]) -> bool:
    if float(component.get("cpu_time_ns", 0)) > 0:
        return True
    return sum(int(value) for value in component.get("softirq", {}).values()) > 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--duration", type=float, required=True)
    parser.add_argument("--cpu-set", required=True)
    parser.add_argument("--user-component", action="append", default=[],
                        metavar="NAME:PID:CPUS")
    parser.add_argument("--kernel-component", action="append", default=[],
                        metavar="NAME:CPUS")
    args = parser.parse_args()
    if args.duration <= 0 or args.duration > 60:
        parser.error("duration must be within (0, 60] seconds")
    dut_cpus = parse_cpu_set(args.cpu_set)
    users = [(name, int(pid), parse_cpu_set(cpus))
             for name, pid, cpus in
             (cpu_spec(value, 3) for value in args.user_component)]
    kernels = [(name, parse_cpu_set(cpus)) for name, cpus in
               (cpu_spec(value, 2) for value in args.kernel_component)]
    before_tasks = {pid: task_snapshot(pid) for _, pid, _ in users}
    before_cpu = cpu_snapshot()
    before_softirq = softirq_snapshot()
    started = time.monotonic()
    time.sleep(args.duration)
    elapsed = time.monotonic() - started
    after_tasks = {pid: task_snapshot(pid) for _, pid, _ in users}
    after_cpu = cpu_snapshot()
    after_softirq = softirq_snapshot()
    overall = cpu_deltas(before_cpu, after_cpu, dut_cpus, elapsed)
    components: list[dict[str, Any]] = []
    for name, pid, cpus in users:
        components.append({"component": name, "domain": "userspace", "pid": pid,
                           "cpus": sorted(cpus), "cpu_time_ns":
                           task_delta(before_tasks[pid], after_tasks[pid], cpus)})
    for name, cpus in kernels:
        delta = cpu_deltas(before_cpu, after_cpu, cpus, elapsed)
        components.append({"component": name, "domain": "kernel",
                           "cpus": sorted(cpus),
                           "cpu_time_ns": delta["kernel_cpu_time_ns"],
                           "softirq": softirq_delta(before_softirq, after_softirq, cpus)})
    required = [item[0] for item in users] + [item[0] for item in kernels]
    result = {"schema_version": 1, "duration_seconds": elapsed,
              "cpu_set": sorted(dut_cpus), "required_components": required,
              "components": components,
              "active_core_equivalents": overall["active_core_equivalents"],
              "aggregate_cpu_utilization_pct":
                  overall["active_core_equivalents"] * 100,
              "cpu_ticks": overall,
              "passed": all(has_evidence(item) for item in components)}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n",
                           encoding="utf-8")
    print(args.output)
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
