#!/usr/bin/env python3
"""Capture raw sysfs and ethtool NIC counters without external modules."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import shutil
import subprocess
from typing import Any


def read_counter(path: pathlib.Path) -> int | None:
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def capture(interface: str) -> dict[str, Any]:
    base = pathlib.Path("/sys/class/net") / interface
    if not base.is_dir():
        raise ValueError(f"interface does not exist: {interface}")
    device = base / "device"
    pci = None
    numa = None
    try:
        pci = device.resolve().name
    except OSError:
        pass
    try:
        numa = int((device / "numa_node").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        pass

    statistics = {
        path.name: value
        for path in sorted((base / "statistics").iterdir())
        if (value := read_counter(path)) is not None
    }
    ethtool = {"available": False, "returncode": None, "stdout": "", "stderr": ""}
    binary = shutil.which("ethtool")
    if binary:
        completed = subprocess.run(
            [binary, "-S", interface], text=True, capture_output=True, check=False
        )
        ethtool = {
            "available": True,
            "returncode": completed.returncode,
            "stdout": completed.stdout,
            "stderr": completed.stderr,
        }
        parsed_statistics = {}
        if completed.returncode == 0:
            for line in completed.stdout.splitlines()[1:]:
                name, separator, raw_value = line.strip().partition(":")
                if not separator:
                    continue
                try:
                    parsed_statistics[name] = int(raw_value.strip())
                except ValueError:
                    continue
        ethtool["statistics"] = parsed_statistics
    return {
        "interface": interface,
        "pci": pci,
        "numa_node": numa,
        "sysfs": statistics,
        "ethtool": ethtool,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=pathlib.Path, required=True)
    parser.add_argument("interfaces", nargs="+")
    args = parser.parse_args()
    payload = {
        "schema_version": 1,
        "captured_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "interfaces": {name: capture(name) for name in args.interfaces},
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
