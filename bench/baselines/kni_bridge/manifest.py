#!/usr/bin/env python3
"""Write checksummed KNI compatibility build metadata."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import subprocess
from pathlib import Path


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def output(*args: str) -> str:
    return subprocess.check_output(args, text=True).strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--module", type=Path, required=True)
    parser.add_argument("--app", type=Path, required=True)
    parser.add_argument("--patch", type=Path, required=True)
    args = parser.parse_args()

    payload = {
        "schema_version": 1,
        "dpdk_version": "20.05.0",
        "source_sha": args.source_sha,
        "kernel_release": platform.release(),
        "kernel_build": f"/lib/modules/{platform.release()}/build",
        "compatibility_scope": "kernel-api-only",
        "patch": {
            "path": str(args.patch),
            "sha256": sha256(args.patch),
        },
        "module": {
            "path": str(args.module),
            "sha256": sha256(args.module),
            "vermagic": output("modinfo", "-F", "vermagic", str(args.module)),
        },
        "app": {
            "path": str(args.app),
            "sha256": sha256(args.app),
        },
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
