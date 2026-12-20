#!/usr/bin/env python3
"""Periodic NIC/kernel counter snapshots during a measurement window.

Writes JSON Lines, one record per interface per period, to --output:

  {"kind":"header", ...}                      clocks, arguments, full first
                                              ethtool -S of every interface
  {"kind":"sample","seq":n,"iface":...,       ethtool -S counters selected by
   "t_mono_start_ns":..,"t_mono_end_ns":..,   --counter-regex (and the queues
   "t_real_ns":..,"counters":{...}}           in --queues), bracketed by
                                              CLOCK_MONOTONIC before/after the
                                              ethtool call
  {"kind":"kernel","seq":n,...}               /proc/softirqs NET_RX/NET_TX and
                                              /proc/stat rows of --cpus
  {"kind":"footer", ...}                      sample count, late periods

CLOCK_MONOTONIC (time.monotonic_ns on Linux) is the clock of the manager's
ingress series, so the two align directly; CLOCK_REALTIME aligns with the
generator series. The counter value was read somewhere inside
[t_mono_start_ns, t_mono_end_ns]; the analysis keeps that uncertainty.

Runs until SIGTERM/SIGINT or --duration. It only reads counters (ethtool -S,
procfs); it changes nothing on the NIC. Started by bench/paper/measure_point.py
when BENCH_NIC_SERIES=1.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

# Counters that bear on receive-buffer availability on mlx5. Device-wide
# names are kept as is; per-queue names (rxN_*, chN_*) only for --queues.
DEFAULT_REGEX = (
    r"^(rx_out_of_buffer|rx_wqe_err|rx_buffer_passed_thres_phy|"
    r"rx_discards_phy|rx_packets_phy|rx_bytes_phy|rx_packets|rx_bytes|"
    r"rx_xsk_.*|rx_xdp_.*|rx_cqe_.*|rx_congst_umr|rx_mpwqe_.*|"
    r"rx_buff_alloc_err|rx_cache_.*|rx_prio\d+_(packets|discards|buf_discard|"
    r"cong_discard|marked)|rx_.*pause.*|tx_.*pause.*|rx_steer_missed_packets|"
    r"rx_vport_.*packets|rx_if_down_packets|rx_crc_errors_phy|"
    r"ch_(poll|arm|events|aff_change|force_irq|eq_rearm)|"
    r"QUEUE_(.*))$"
)
QUEUE_FIELDS = r"(.*)"  # every per-queue counter of the selected queues


def parse_ethtool_stats(text: str) -> dict[str, int]:
    """Parse `ethtool -S` output into {name: int}, skipping non-integers."""
    stats: dict[str, int] = {}
    for line in text.splitlines():
        name, separator, raw = line.strip().partition(":")
        if not separator or not name or name.startswith("NIC statistics"):
            continue
        try:
            stats[name.strip()] = int(raw.strip())
        except ValueError:
            continue
    return stats


def build_selector(regex: str, queues: list[int], keep_all: bool):
    if keep_all:
        return lambda name: True
    queue_alt = "|".join(str(q) for q in queues) if queues else r"(?!x)x"
    pattern = regex.replace(
        "QUEUE_(.*)",
        rf"(rx|tx|ch|xsk|rx_xsk|tx_xsk)({queue_alt})_{QUEUE_FIELDS}")
    compiled = re.compile(pattern)
    return lambda name: compiled.match(name) is not None


def parse_softirqs(text: str, rows=("NET_RX", "NET_TX")) -> dict[str, list[int]]:
    result = {}
    for line in text.splitlines():
        head, _, rest = line.partition(":")
        if head.strip() in rows:
            result[head.strip()] = [int(v) for v in rest.split()]
    return result


def parse_proc_stat(text: str, cpus: set[int]) -> dict[str, list[int]]:
    result = {}
    for line in text.splitlines():
        fields = line.split()
        if fields and fields[0].startswith("cpu") and fields[0][3:].isdigit():
            if int(fields[0][3:]) in cpus:
                result[fields[0]] = [int(v) for v in fields[1:]]
    return result


def parse_cpus(text: str) -> set[int]:
    cpus: set[int] = set()
    for part in filter(None, (p.strip() for p in text.split(","))):
        low, _, high = part.partition("-")
        cpus.update(range(int(low), int(high or low) + 1))
    return cpus


class Sampler:
    def __init__(self, args, runner=None, reader=None, clock=None):
        self.args = args
        self.select = build_selector(args.counter_regex, args.queues, args.all)
        self.cpus = parse_cpus(args.cpus) if args.cpus else set()
        self.runner = runner or self._run_ethtool
        self.reader = reader or (lambda path: Path(path).read_text())
        self.mono = (clock or {}).get("mono", time.monotonic_ns)
        self.real = (clock or {}).get("real", time.time_ns)
        self.stop = False
        self.binary = shutil.which("ethtool") or "ethtool"

    def _run_ethtool(self, iface: str) -> str:
        done = subprocess.run([self.binary, "-S", iface], text=True,
                              capture_output=True, check=False, timeout=5)
        if done.returncode != 0:
            raise RuntimeError(f"ethtool -S {iface}: {done.stderr.strip()}")
        return done.stdout

    def snapshot(self, iface: str) -> tuple[int, int, dict[str, int]]:
        start = self.mono()
        text = self.runner(iface)
        end = self.mono()
        return start, end, parse_ethtool_stats(text)

    def run(self, out) -> int:
        header = {"kind": "header", "schema": "nic-series/1",
                  "interfaces": self.args.interfaces,
                  "queues": self.args.queues, "interval_ms": self.args.interval_ms,
                  "counter_regex": None if self.args.all else self.args.counter_regex,
                  "cpus": sorted(self.cpus),
                  "t_mono_ns": self.mono(), "t_real_ns": self.real(),
                  "full_first": {}}
        for iface in self.args.interfaces:
            try:
                header["full_first"][iface] = self.snapshot(iface)[2]
            except (RuntimeError, OSError, subprocess.SubprocessError) as error:
                header["full_first"][iface] = {"error": str(error)}
        out.write(json.dumps(header, sort_keys=True) + "\n")
        period = self.args.interval_ms * 1_000_000
        deadline = (self.mono() + self.args.duration * 1_000_000_000
                    if self.args.duration else None)
        next_ns = self.mono()
        seq = late = errors = 0
        while not self.stop and (deadline is None or self.mono() < deadline):
            real = self.real()
            for iface in self.args.interfaces:
                try:
                    start, end, stats = self.snapshot(iface)
                except (RuntimeError, OSError, subprocess.SubprocessError) as error:
                    errors += 1
                    out.write(json.dumps({"kind": "error", "seq": seq,
                                          "iface": iface,
                                          "error": str(error)}) + "\n")
                    continue
                out.write(json.dumps({
                    "kind": "sample", "seq": seq, "iface": iface,
                    "t_mono_start_ns": start, "t_mono_end_ns": end,
                    "t_real_ns": real,
                    "counters": {k: v for k, v in stats.items() if self.select(k)},
                }, sort_keys=True) + "\n")
            if self.cpus or self.args.softirqs:
                record = {"kind": "kernel", "seq": seq, "t_mono_ns": self.mono()}
                try:
                    record["softirqs"] = parse_softirqs(self.reader("/proc/softirqs"))
                    if self.cpus:
                        record["stat"] = parse_proc_stat(self.reader("/proc/stat"),
                                                         self.cpus)
                except OSError as error:
                    record["error"] = str(error)
                out.write(json.dumps(record, sort_keys=True) + "\n")
            out.flush()
            seq += 1
            next_ns += period
            now = self.mono()
            if now >= next_ns:
                late += 1
                next_ns = now + period
            else:
                self.sleep((next_ns - now) / 1e9)
        out.write(json.dumps({"kind": "footer", "samples": seq,
                              "late_periods": late, "errors": errors,
                              "t_mono_ns": self.mono()}) + "\n")
        out.flush()
        return 0

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--interval-ms", type=int, default=100)
    parser.add_argument("--duration", type=int, default=0,
                        help="seconds; 0 = until SIGTERM/SIGINT")
    parser.add_argument("--queues", type=lambda s: [int(q) for q in s.split(",") if q],
                        default=[0], help="per-queue counters to keep (default 0)")
    parser.add_argument("--counter-regex", default=DEFAULT_REGEX)
    parser.add_argument("--all", action="store_true", help="keep every counter")
    parser.add_argument("--cpus", default="", help="CPU list for /proc/stat rows")
    parser.add_argument("--softirqs", action="store_true",
                        help="record /proc/softirqs even without --cpus")
    parser.add_argument("interfaces", nargs="+")
    args = parser.parse_args(argv)
    if not 1 <= args.interval_ms <= 60_000:
        parser.error("--interval-ms must be 1..60000")
    return args


def main(argv=None) -> int:
    args = parse_args(argv)
    sampler = Sampler(args)

    def stop(_signum, _frame):
        sampler.stop = True
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as out:
        return sampler.run(out)


if __name__ == "__main__":
    sys.exit(main())
